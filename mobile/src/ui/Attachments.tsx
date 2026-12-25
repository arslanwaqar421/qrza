/** A record's attached images: the list, adding one, viewing one and removing. */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AccessibilityInfo,
  ActivityIndicator,
  Alert,
  Image,
  Modal,
  Text,
  View,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { AbortedError, ApiError, messageFor, SignedOutError } from "../api/errors";
import {
  type Attachment,
  type AttachTarget,
  type LocalImage,
  detachReceipt,
  getFileUrl,
  resumeAttach,
  uploadAndAttach,
  type UploadOutcome,
  type UploadPurpose,
  type UploadStage,
} from "../api/files";
import { formatMoment } from "../data/dates";
import { pickImage, type PickSource } from "../data/pickImage";
import { useScreenFocus } from "../data/useScreenFocus";
import { Button } from "./Button";
import { Notice } from "./Notice";
import { Row } from "./Row";
import { TextButton } from "./TextButton";
import { makeStyles, space } from "./theme";

type Props = {
  workspaceId: string;
  target: AttachTarget;
  purpose: UploadPurpose;
  /** What one of these is called, capitalised: "Receipt". */
  noun: string;
  items: Attachment[];
  canAdd: boolean;
  /** Who may remove one; leave out where nothing is ever removed. */
  canRemove?: (item: Attachment) => boolean;
  /** The section's title; the plural of `noun` when left out. */
  heading?: string;
  /** Said above the sources, before anything is picked. */
  addWarning?: string;
  nameOf: (userId: string) => string;
  /** The record changed: load it again. */
  onChanged: () => void;
  /** One already picked, to upload as soon as this shows. */
  start?: LocalImage;
};

const STAGE_TEXT: Record<UploadStage, string> = {
  uploading: "Uploading",
  checking: "Checking the image",
};
const REFUSED = "This image couldn't be accepted. Try another one.";
const STILL_CHECKING = "The image is still being checked. Try again in a moment.";

const SOURCES: { source: PickSource; title: string }[] = [
  { source: "camera", title: "Take a photo" },
  { source: "library", title: "Choose from photos" },
  { source: "file", title: "Choose a file" },
];

export function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function Attachments({
  workspaceId,
  target,
  purpose,
  noun,
  items,
  canAdd,
  canRemove,
  heading,
  addWarning,
  nameOf,
  onChanged,
  start,
}: Props) {
  const styles = useStyles();
  const [choosing, setChoosing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [stage, setStage] = useState<UploadStage | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // An uploaded file still waiting to be attached.
  const [waiting, setWaiting] = useState<string | null>(null);
  const [removed, setRemoved] = useState<string[]>([]);
  const [viewing, setViewing] = useState<{ fileId: string; label: string } | null>(null);
  // The one piece of work running; leaving the screen aborts it.
  const work = useRef<AbortController | null>(null);
  const confirming = useRef(false);

  useScreenFocus(
    useCallback(
      () => () => {
        work.current?.abort();
        work.current = null;
        setBusy(false);
        setStage(null);
        setChoosing(false);
        setViewing(null);
      },
      [],
    ),
  );

  const noneLeft = noun.toLowerCase();
  const shown = items
    .filter((item) => !removed.includes(item.file_id))
    .sort((a, b) => Date.parse(a.attached_at) - Date.parse(b.attached_at));

  function say(message: string) {
    setNotice(message);
    AccessibilityInfo.announceForAccessibility(message);
  }

  function showStage(next: UploadStage) {
    setStage(next);
    AccessibilityInfo.announceForAccessibility(STAGE_TEXT[next]);
  }

  /** Run one piece of work at a time, saying nothing once it is aborted. */
  async function run(task: (signal: AbortSignal) => Promise<void>) {
    if (work.current) return;
    const controller = new AbortController();
    work.current = controller;
    setBusy(true);
    setNotice(null);
    try {
      await task(controller.signal);
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error instanceof AbortedError || error instanceof SignedOutError) return;
      say(messageFor(error));
      // The record changed or is out of reach: show it as it is now.
      if (error instanceof ApiError && [403, 404, 409].includes(error.status)) onChanged();
    } finally {
      if (work.current === controller) {
        work.current = null;
        setBusy(false);
        setStage(null);
      }
    }
  }

  function finish(outcome: UploadOutcome) {
    setWaiting(outcome.status === "waiting" ? outcome.fileId : null);
    if (outcome.status === "attached") {
      AccessibilityInfo.announceForAccessibility(`${noun} added`);
      onChanged();
    } else if (outcome.status === "refused") {
      say(REFUSED);
    } else {
      say(outcome.error === null ? STILL_CHECKING : messageFor(outcome.error));
    }
  }

  function add(source: PickSource) {
    return run(async (signal) => {
      const picked = await pickImage(source);
      if (signal.aborted || picked.status === "cancelled") return;
      if (picked.status === "refused") {
        say(picked.message);
        return;
      }
      await upload(picked.image, signal);
    });
  }

  async function upload(image: LocalImage, signal: AbortSignal) {
    setChoosing(false);
    setWaiting(null);
    const outcome = await uploadAndAttach({
      workspaceId,
      purpose,
      target,
      image,
      signal,
      onStage: showStage,
    });
    if (!signal.aborted) finish(outcome);
  }

  const started = useRef(false);
  useEffect(() => {
    if (!start || started.current) return;
    started.current = true;
    void run((signal) => upload(start, signal));
    // Once, with what the first render was given.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function retry(fileId: string) {
    return run(async (signal) => {
      showStage("checking");
      try {
        const outcome = await resumeAttach(workspaceId, target, fileId, signal);
        if (!signal.aborted) finish(outcome);
      } catch (error) {
        // This file can't be attached any more, so stop offering it.
        if (!signal.aborted) setWaiting(null);
        throw error;
      }
    });
  }

  function remove(fileId: string) {
    return run(async (signal) => {
      try {
        await detachReceipt(workspaceId, target.id, fileId, signal);
      } catch (error) {
        if (!(error instanceof ApiError && error.code === "attachment_not_found")) throw error;
        if (!signal.aborted) say(messageFor(error));
      }
      if (signal.aborted) return;
      setRemoved((ids) => [...ids, fileId]);
      onChanged();
    });
  }

  function confirmRemove(fileId: string) {
    if (confirming.current || work.current) return;
    confirming.current = true;
    const closed = () => {
      confirming.current = false;
    };
    Alert.alert(
      `Remove this ${noneLeft}?`,
      "Others will no longer see it here.",
      [
        { text: "Cancel", style: "cancel", onPress: closed },
        {
          text: "Remove",
          style: "destructive",
          onPress: () => {
            closed();
            return remove(fileId);
          },
        },
      ],
      { cancelable: true, onDismiss: closed },
    );
  }

  return (
    <View style={styles.list}>
      <Text style={styles.heading} accessibilityRole="header">
        {heading ?? `${noun}s`}
      </Text>
      {shown.length === 0 ? <Text style={styles.muted}>{`No ${noneLeft}s yet.`}</Text> : null}
      {shown.map((item, index) => {
        const label = `${noun} ${index + 1}`;
        return (
          <View key={item.file_id}>
            <Row
              icon="receipt"
              title={label}
              subtitle={`${nameOf(item.attached_by)} · ${formatMoment(item.attached_at)}`}
              detail={formatSize(item.size_bytes)}
              accessibilityHint="Shows the image"
              onPress={() => setViewing({ fileId: item.file_id, label })}
            />
            {canRemove?.(item) ? (
              <TextButton
                title="Remove"
                accessibilityLabel={`Remove ${label.toLowerCase()}`}
                danger
                disabled={busy}
                onPress={() => confirmRemove(item.file_id)}
              />
            ) : null}
          </View>
        );
      })}

      <Notice message={notice} />
      {stage ? (
        <View style={styles.progress}>
          <ActivityIndicator accessibilityLabel={STAGE_TEXT[stage]} />
          <Text style={styles.muted}>{STAGE_TEXT[stage]}</Text>
        </View>
      ) : null}

      {canAdd && waiting && !stage ? (
        <Button title="Try again" onPress={() => retry(waiting)} disabled={busy} />
      ) : null}
      {canAdd && !choosing ? (
        <Button
          title={`Add ${noneLeft}`}
          variant="secondary"
          disabled={busy}
          onPress={() => {
            setNotice(null);
            setChoosing(true);
          }}
        />
      ) : null}
      {canAdd && choosing ? (
        <>
          {addWarning ? <Text style={styles.muted}>{addWarning}</Text> : null}
          {SOURCES.map(({ source, title }) => (
            <Button
              key={source}
              title={title}
              variant="secondary"
              disabled={busy}
              onPress={() => add(source)}
            />
          ))}
          <Button
            title="Don't add"
            variant="secondary"
            disabled={busy}
            onPress={() => setChoosing(false)}
          />
        </>
      ) : null}

      {viewing ? (
        <ImageViewer
          workspaceId={workspaceId}
          fileId={viewing.fileId}
          label={viewing.label}
          onClose={() => setViewing(null)}
        />
      ) : null}
    </View>
  );
}

function ImageViewer({
  workspaceId,
  fileId,
  label,
  onClose,
}: {
  workspaceId: string;
  fileId: string;
  label: string;
  onClose: () => void;
}) {
  const styles = useStyles();
  // Each attempt asks for a fresh link.
  const [attempt, setAttempt] = useState(0);
  const [url, setUrl] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    getFileUrl(workspaceId, fileId, controller.signal)
      .then((link) => {
        if (!controller.signal.aborted) setUrl(link.url);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || error instanceof SignedOutError) return;
        setProblem(messageFor(error));
      });
    return () => controller.abort();
  }, [workspaceId, fileId, attempt]);

  function retry() {
    setUrl(null);
    setProblem(null);
    setLoaded(false);
    setAttempt((n) => n + 1);
  }

  return (
    <Modal visible animationType="fade" onRequestClose={onClose}>
      <SafeAreaView style={styles.viewer} accessibilityViewIsModal>
        <View style={styles.stage}>
          {problem ? (
            <>
              <Notice message={problem} />
              <Button title="Try again" variant="secondary" onPress={retry} />
            </>
          ) : (
            <>
              {url ? (
                <Image
                  key={attempt}
                  source={{ uri: url }}
                  style={styles.image}
                  resizeMode="contain"
                  accessible
                  accessibilityLabel={`${label} image`}
                  onLoad={() => setLoaded(true)}
                  onError={() => setProblem("The image couldn't be loaded.")}
                />
              ) : null}
              {!loaded ? (
                <ActivityIndicator style={styles.spinner} accessibilityLabel="Loading" />
              ) : null}
            </>
          )}
        </View>
        <Button title="Close" variant="secondary" onPress={onClose} />
      </SafeAreaView>
    </Modal>
  );
}

const useStyles = makeStyles((colors) => ({
  list: { gap: space.sm },
  heading: { fontSize: 20, fontWeight: "700", color: colors.text, marginTop: space.md },
  muted: { fontSize: 15, color: colors.muted },
  progress: { flexDirection: "row", alignItems: "center", gap: space.xs },
  viewer: { flex: 1, padding: space.md, gap: space.md, backgroundColor: colors.background },
  stage: { flex: 1, justifyContent: "center", gap: space.md },
  image: { flex: 1 },
  spinner: { position: "absolute", alignSelf: "center" },
}));

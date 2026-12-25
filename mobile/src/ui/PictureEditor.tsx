/** A picture shown large, with buttons to choose another or remove it. Saves as soon as one is picked. */

import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Text, View } from "react-native";

import { AbortedError, messageFor, SignedOutError } from "../api/errors";
import {
  pictureUpload,
  type PictureTarget,
  removePicture,
  resumeAttach,
  uploadAndAttach,
  type UploadOutcome,
} from "../api/files";
import { pickImage, type PickSource } from "../data/pickImage";
import { useScreenFocus } from "../data/useScreenFocus";
import { Button } from "./Button";
import { Notice } from "./Notice";
import { Picture } from "./Picture";
import { makeStyles, space, useColors } from "./theme";

type Props = {
  target: PictureTarget;
  name: string;
  id: string | null | undefined;
  /** What it is called in the buttons: "photo", "logo", "picture". */
  noun: string;
  hint?: string;
  onChanged: (id: string | null) => void;
};

const SHOWN_AS = { avatar: "person", logo: "workspace", group: "group" } as const;
const REFUSED = "This image couldn't be accepted. Try another one.";
const STILL_CHECKING = "The image is still being checked. Try again in a moment.";

export function PictureEditor({ target, name, id, noun, hint, onChanged }: Props) {
  const styles = useStyles();
  const colors = useColors();
  const [choosing, setChoosing] = useState(false);
  const [busy, setBusy] = useState<"saving" | "removing" | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // An uploaded image still waiting to be shown.
  const [waiting, setWaiting] = useState<{ workspaceId: string; fileId: string } | null>(null);
  const work = useRef<AbortController | null>(null);

  // Leaving the screen stops the work.
  useScreenFocus(
    useCallback(
      () => () => {
        work.current?.abort();
        work.current = null;
        setBusy(null);
        setChoosing(false);
      },
      [],
    ),
  );

  function say(message: string) {
    setNotice(message);
    AccessibilityInfo.announceForAccessibility(message);
  }

  async function run(kind: "saving" | "removing", task: (signal: AbortSignal) => Promise<void>) {
    if (work.current) return;
    const controller = new AbortController();
    work.current = controller;
    setBusy(kind);
    setNotice(null);
    try {
      await task(controller.signal);
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error instanceof AbortedError || error instanceof SignedOutError) return;
      say(messageFor(error));
    } finally {
      if (work.current === controller) {
        work.current = null;
        setBusy(null);
      }
    }
  }

  function finish(workspaceId: string, outcome: UploadOutcome) {
    setWaiting(outcome.status === "waiting" ? { workspaceId, fileId: outcome.fileId } : null);
    if (outcome.status === "attached") {
      AccessibilityInfo.announceForAccessibility(`New ${noun} saved`);
      onChanged(outcome.fileId);
    } else if (outcome.status === "refused") {
      say(REFUSED);
    } else {
      say(outcome.error === null ? STILL_CHECKING : messageFor(outcome.error));
    }
  }

  const pick = (source: PickSource) =>
    run("saving", async (signal) => {
      const picked = await pickImage(source);
      if (signal.aborted || picked.status === "cancelled") return;
      if (picked.status === "refused") {
        say(picked.message);
        return;
      }
      setChoosing(false);
      setWaiting(null);
      const upload = await pictureUpload(target, signal);
      const outcome = await uploadAndAttach({ ...upload, target, image: picked.image, signal });
      if (!signal.aborted) finish(upload.workspaceId, outcome);
    });

  const retry = (file: { workspaceId: string; fileId: string }) =>
    run("saving", async (signal) => {
      const outcome = await resumeAttach(file.workspaceId, target, file.fileId, signal);
      if (!signal.aborted) finish(file.workspaceId, outcome);
    });

  const remove = () =>
    run("removing", async (signal) => {
      await removePicture(target, signal);
      if (signal.aborted) return;
      setWaiting(null);
      AccessibilityInfo.announceForAccessibility(`The ${noun} is removed`);
      onChanged(null);
    });

  return (
    <View style={styles.box}>
      <View style={styles.row}>
        <Picture
          name={name}
          id={id}
          kind={SHOWN_AS[target.kind]}
          size={80}
          tone={target.kind === "avatar" ? colors.people[0] : undefined}
        />
        <View style={styles.actions}>
          {choosing ? (
            <>
              <Button
                title="Take a photo"
                variant="secondary"
                onPress={() => void pick("camera")}
                disabled={busy !== null}
              />
              <Button
                title="Choose from photos"
                variant="secondary"
                onPress={() => void pick("library")}
                disabled={busy !== null}
              />
              <Button
                title="Cancel"
                variant="secondary"
                onPress={() => setChoosing(false)}
                disabled={busy !== null}
              />
            </>
          ) : (
            <>
              <Button
                title={id ? `Change ${noun}` : `Add a ${noun}`}
                variant="secondary"
                onPress={() => {
                  setNotice(null);
                  setChoosing(true);
                }}
                busy={busy === "saving"}
                disabled={busy !== null}
              />
              {id ? (
                <Button
                  title={`Remove ${noun}`}
                  variant="secondary"
                  onPress={() => void remove()}
                  busy={busy === "removing"}
                  disabled={busy !== null}
                />
              ) : null}
            </>
          )}
        </View>
      </View>
      {hint ? <Text style={styles.hint}>{hint}</Text> : null}
      <Notice message={notice} />
      {waiting && busy === null ? (
        <Button title="Try again" onPress={() => void retry(waiting)} />
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  box: { gap: space.xs },
  row: { flexDirection: "row", alignItems: "center", gap: space.md },
  actions: { flex: 1, gap: space.xs },
  hint: { fontSize: 13, color: colors.muted },
}));

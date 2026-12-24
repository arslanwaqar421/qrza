/**
 * One image from the camera, the photo library or a file, checked against what
 * the API takes before anything is sent.
 */

import * as DocumentPicker from "expo-document-picker";
import { File } from "expo-file-system";
import * as ImagePicker from "expo-image-picker";
import { Platform } from "react-native";

import { IMAGE_TYPES, type LocalImage, MAX_FILE_BYTES } from "../api/files";

export type PickSource = "camera" | "library" | "file";

export type PickResult =
  | { status: "picked"; image: LocalImage }
  | { status: "cancelled" }
  | { status: "refused"; message: string };

export const CAMERA_REFUSED =
  "QRZA can't use the camera. Turn on camera access for QRZA in Settings, or choose a photo or file instead.";
export const WRONG_TYPE = "Only JPEG, PNG or WEBP images can be added.";
export const TOO_LARGE = "That image is over 10 MB. Choose a smaller one.";
export const UNREADABLE = "That image couldn't be read. Try another one.";

function check(uri: string, mimeType: string | undefined): PickResult {
  const type = (mimeType ?? "").toLowerCase();
  if (!(IMAGE_TYPES as readonly string[]).includes(type)) {
    return { status: "refused", message: WRONG_TYPE };
  }
  // The file's real size: a picker may report the original's, not the copy's.
  const size = new File(uri).size;
  if (!size) return { status: "refused", message: UNREADABLE };
  if (size > MAX_FILE_BYTES) return { status: "refused", message: TOO_LARGE };
  return { status: "picked", image: { uri, type, size } };
}

export async function pickImage(source: PickSource): Promise<PickResult> {
  if (source === "file") {
    const result = await DocumentPicker.getDocumentAsync({
      type: [...IMAGE_TYPES],
      copyToCacheDirectory: true,
      multiple: false,
    });
    if (result.canceled) return { status: "cancelled" };
    return check(result.assets[0].uri, result.assets[0].mimeType);
  }

  let result: ImagePicker.ImagePickerResult;
  if (source === "camera") {
    // Asked only here, when the camera is wanted.
    const permission = await ImagePicker.requestCameraPermissionsAsync();
    if (!permission.granted) return { status: "refused", message: CAMERA_REFUSED };
    result = await ImagePicker.launchCameraAsync({ mediaTypes: ["images"], quality: 0.8 });
  } else {
    result = await ImagePicker.launchImageLibraryAsync({
      mediaTypes: ["images"],
      // iOS: have a HEIC photo handed over, and written, as JPEG. Android
      // copies the file as it is at quality 1; re-encoding there would write
      // JPEG bytes under a WEBP name and type.
      preferredAssetRepresentationMode:
        ImagePicker.UIImagePickerPreferredAssetRepresentationMode.Compatible,
      quality: Platform.OS === "ios" ? 0.9 : 1,
    });
  }
  if (result.canceled) return { status: "cancelled" };
  return check(result.assets[0].uri, result.assets[0].mimeType);
}

import { CAMERA_REFUSED, pickImage, TOO_LARGE, UNREADABLE, WRONG_TYPE } from "../src/data/pickImage";

const mockPicker = {
  requestCameraPermissionsAsync: jest.fn(),
  launchCameraAsync: jest.fn(),
  launchImageLibraryAsync: jest.fn(),
};
jest.mock("expo-image-picker", () => ({
  requestCameraPermissionsAsync: () => mockPicker.requestCameraPermissionsAsync(),
  launchCameraAsync: (options: unknown) => mockPicker.launchCameraAsync(options),
  launchImageLibraryAsync: (options: unknown) => mockPicker.launchImageLibraryAsync(options),
  UIImagePickerPreferredAssetRepresentationMode: { Compatible: "compatible" },
}));
const mockDocument = jest.fn();
jest.mock("expo-document-picker", () => ({
  getDocumentAsync: (options: unknown) => mockDocument(options),
}));
let mockSize = 1000;
jest.mock("expo-file-system", () => ({
  File: class {
    get size() {
      return mockSize;
    }
  },
}));
jest.mock("../src/auth/session", () => ({ session: {} }));

const picked = (mimeType?: string) => ({
  canceled: false,
  assets: [{ uri: "file:///cache/r", mimeType }],
});

beforeEach(() => {
  mockSize = 1000;
  mockPicker.requestCameraPermissionsAsync.mockResolvedValue({ granted: true });
});

describe("pickImage", () => {
  it("returns the image's uri, type and real size", async () => {
    mockPicker.launchImageLibraryAsync.mockResolvedValue(picked("image/jpeg"));
    await expect(pickImage("library")).resolves.toEqual({
      status: "picked",
      image: { uri: "file:///cache/r", type: "image/jpeg", size: 1000 },
    });
    expect(mockPicker.launchImageLibraryAsync).toHaveBeenCalledWith(
      expect.objectContaining({ preferredAssetRepresentationMode: "compatible" }),
    );
    expect(mockPicker.requestCameraPermissionsAsync).not.toHaveBeenCalled();
  });

  it.each(["camera", "library", "file"] as const)("does nothing when %s is cancelled", async (source) => {
    const cancelled = { canceled: true, assets: null };
    mockPicker.launchCameraAsync.mockResolvedValue(cancelled);
    mockPicker.launchImageLibraryAsync.mockResolvedValue(cancelled);
    mockDocument.mockResolvedValue(cancelled);
    await expect(pickImage(source)).resolves.toEqual({ status: "cancelled" });
  });

  it("explains a refused camera and doesn't open it", async () => {
    mockPicker.requestCameraPermissionsAsync.mockResolvedValue({ granted: false });
    await expect(pickImage("camera")).resolves.toEqual({
      status: "refused",
      message: CAMERA_REFUSED,
    });
    expect(mockPicker.launchCameraAsync).not.toHaveBeenCalled();
  });

  it.each(["image/heic", "application/pdf", undefined])("refuses the type %s", async (type) => {
    mockDocument.mockResolvedValue(picked(type));
    await expect(pickImage("file")).resolves.toEqual({ status: "refused", message: WRONG_TYPE });
  });

  it("takes exactly 10 MB and refuses more, or an empty file", async () => {
    mockDocument.mockResolvedValue(picked("image/webp"));
    mockSize = 10 * 1024 * 1024;
    await expect(pickImage("file")).resolves.toMatchObject({ status: "picked" });
    mockSize += 1;
    await expect(pickImage("file")).resolves.toEqual({ status: "refused", message: TOO_LARGE });
    mockSize = 0;
    await expect(pickImage("file")).resolves.toEqual({ status: "refused", message: UNREADABLE });
  });
});

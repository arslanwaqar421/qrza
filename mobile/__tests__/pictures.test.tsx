import { act, fireEvent, render, screen, waitFor } from "@testing-library/react-native";

import { ApiError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import { pictureUpload } from "../src/api/files";
import { initials, Picture } from "../src/ui/Picture";
import { PictureEditor } from "../src/ui/PictureEditor";
import { ProviderLogo } from "../src/ui/ProviderLogo";

const mockApi = { handler: (() => undefined) as (path: string, o: RequestOptions) => unknown };
let mockSignOut: (() => void) | null = null;
const mockAuthorized = jest.fn(async (path: string, options: RequestOptions = {}) =>
  mockApi.handler(path, options),
);
jest.mock("../src/auth/session", () => ({
  session: {
    authorized: (path: string, options?: RequestOptions) => mockAuthorized(path, options),
    onSignOut: (task: () => void) => {
      mockSignOut = task;
      return () => {};
    },
  },
}));
const mockPick = jest.fn();
jest.mock("../src/data/pickImage", () => ({ pickImage: (source: string) => mockPick(source) }));
jest.mock("expo/fetch", () => ({ fetch: jest.fn(async () => ({ ok: true, status: 204 })) }));
jest.mock("expo-file-system", () => ({ File: class {} }));
jest.mock("../src/data/useScreenFocus", () => ({ useScreenFocus: () => {} }));

const DATA = "data:image/webp;base64,UklGRg==";
const calls = () =>
  mockAuthorized.mock.calls.map(([path, options]) => `${options?.method ?? "GET"} ${path}`);

/** The API taking one upload in ``ws`` and answering ``set`` when it is made the picture. */
function serve(ws: string, set: () => unknown) {
  mockApi.handler = (path, options) => {
    if (path === "/workspaces") return { data: [{ id: ws, type: "personal" }] };
    if (path === `/workspaces/${ws}/uploads`) {
      return { file_id: "new", url: "http://storage.test", fields: {}, expires_at: "" };
    }
    if (path.endsWith("/complete")) return {};
    if (options.method === "PUT") return set();
    if (options.method === "DELETE") return undefined;
    return DATA;
  };
}

beforeEach(() => {
  mockPick.mockResolvedValue({
    status: "picked",
    image: { uri: "file:///p", type: "image/jpeg", size: 10 },
  });
});

describe("initials", () => {
  it.each([
    ["Ayesha Khan", "AK"],
    ["  bilal ", "B"],
    ["Flat 4B Lahore", "FL"],
    ["علی خان", "عخ"],
    ["", "?"],
    [null, "?"],
  ])("%s → %s", (name, expected) => expect(initials(name)).toBe(expected));
});

describe("Picture", () => {
  it("shows initials and asks for nothing without a picture", async () => {
    await render(<Picture name="Ayesha Khan" id={null} kind="person" />);
    expect(screen.getByText("AK", { includeHiddenElements: true })).toBeTruthy();
    expect(mockAuthorized).not.toHaveBeenCalled();
  });

  it("loads a picture once, and again after signing out", async () => {
    mockApi.handler = () => DATA;
    const picture = <Picture name="Ayesha" id="p1" kind="person" />;
    await render(picture);
    const image = await screen.findByTestId("picture-p1", { includeHiddenElements: true });
    expect(image.props.source).toEqual({ uri: DATA });
    await render(picture);
    await screen.findByTestId("picture-p1", { includeHiddenElements: true });
    expect(mockAuthorized.mock.calls).toEqual([["/pictures/p1", { image: true }]]);

    mockSignOut?.();
    await render(picture);
    await waitFor(() => expect(mockAuthorized).toHaveBeenCalledTimes(2));
  });

  it("keeps the initials when it can't be loaded, and tries again next time", async () => {
    mockApi.handler = () => {
      throw new ApiError(404, "picture_not_found", null);
    };
    await render(<Picture name="Bilal" id="gone" kind="person" />);
    await act(async () => {});
    expect(screen.getByText("B", { includeHiddenElements: true })).toBeTruthy();
    await render(<Picture name="Bilal" id="gone" kind="person" />);
    await waitFor(() => expect(mockAuthorized).toHaveBeenCalledTimes(2));
  });
});

describe("PictureEditor", () => {
  it("uploads a profile photo through the person's own workspace and shows it", async () => {
    serve("mine", () => ({ id: "new" }));
    const onChanged = jest.fn();
    await render(
      <PictureEditor
        target={{ kind: "avatar" }}
        name="Ayesha"
        id={null}
        noun="photo"
        onChanged={onChanged}
      />,
    );
    expect(screen.queryByText("Remove photo")).toBeNull();
    await fireEvent.press(screen.getByText("Add a photo"));
    await fireEvent.press(screen.getByText("Choose from photos"));
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith("new"));
    expect(mockPick).toHaveBeenCalledWith("library");
    expect(calls()).toEqual([
      "GET /workspaces",
      "POST /workspaces/mine/uploads",
      "POST /workspaces/mine/uploads/new/complete",
      "PUT /me/avatar",
    ]);
    expect(mockAuthorized.mock.calls[1][1]?.body).toMatchObject({ purpose: "avatar" });
  });

  it.each([
    [{ kind: "logo", workspaceId: "w1" }, "workspace_logo", "/workspaces/w1/logo"],
    [
      { kind: "group", workspaceId: "w1", groupId: "g1" },
      "group_image",
      "/workspaces/w1/groups/g1/image",
    ],
  ] as const)("changes and removes %o", async (target, purpose, path) => {
    serve("w1", () => ({ id: "new" }));
    const onChanged = jest.fn();
    await render(
      <PictureEditor target={target} name="Flat" id="old" noun="logo" onChanged={onChanged} />,
    );
    await fireEvent.press(screen.getByText("Change logo"));
    await fireEvent.press(screen.getByText("Take a photo"));
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith("new"));
    expect(calls()).toContain(`PUT ${path}`);
    await expect(pictureUpload(target)).resolves.toEqual({ workspaceId: "w1", purpose });

    await fireEvent.press(await screen.findByText("Remove logo"));
    await waitFor(() => expect(onChanged).toHaveBeenLastCalledWith(null));
    expect(calls()).toContain(`DELETE ${path}`);
  });

  it("says why it didn't work and changes nothing", async () => {
    serve("w1", () => {
      throw new ApiError(403, "forbidden", null);
    });
    const onChanged = jest.fn();
    await render(
      <PictureEditor
        target={{ kind: "logo", workspaceId: "w1" }}
        name="Flat"
        id={null}
        noun="logo"
        onChanged={onChanged}
      />,
    );
    await fireEvent.press(screen.getByText("Add a logo"));
    await fireEvent.press(screen.getByText("Choose from photos"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    expect(onChanged).not.toHaveBeenCalled();
    expect(screen.getByText("Add a logo")).toBeTruthy();
  });
});

describe("ProviderLogo", () => {
  it.each([
    [{ code: "meezan", name: "Meezan Bank" }, null],
    [{ code: "nbp", name: "National Bank of Pakistan" }, "NBP"],
    [{ code: "newbank", name: "Brand New Bank" }, "BNB"],
  ])("shows %o", async (provider, text) => {
    await render(<ProviderLogo provider={provider} />);
    if (text) expect(screen.getByText(text, { includeHiddenElements: true })).toBeTruthy();
    else expect(screen.queryByText(/./, { includeHiddenElements: true })).toBeNull();
  });
});

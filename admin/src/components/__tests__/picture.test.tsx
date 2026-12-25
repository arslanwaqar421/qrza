// @vitest-environment jsdom
import { existsSync } from "node:fs";
import { join } from "node:path";

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "@/lib/client/__tests__/fixtures";
import { setAvatar, setLogo } from "@/lib/client/files";
import { providerLogo } from "@/lib/client/providers";

import { initials, Picture, PictureEditor } from "../picture";
import { ProviderLogo } from "../provider-logo";

afterEach(cleanup);

const photo = () => new File(["x"], "me.png", { type: "image/png" });

describe("Picture", () => {
  it.each([
    ["Ayesha Khan", "AK"],
    [" bilal ", "B"],
    ["علی خان", "عخ"],
    [null, "?"],
  ])("shows the initials of %s", (name, expected) => expect(initials(name)).toBe(expected));

  it("shows the picture, and initials when it can't be loaded", () => {
    const { container, rerender } = render(<Picture name="Ayesha Khan" id="p1" kind="person" />);
    const image = container.querySelector("img")!;
    expect(image.getAttribute("src")).toBe("/api/pictures/p1");
    fireEvent.error(image);
    expect(container.textContent).toBe("AK");
    // A new picture gets its own chance.
    rerender(<Picture name="Ayesha Khan" id="p2" kind="person" />);
    expect(container.querySelector("img")?.getAttribute("src")).toBe("/api/pictures/p2");
  });
});

describe("PictureEditor", () => {
  it("uploads a photo in the personal workspace and sets it", async () => {
    const calls = stubFetch({
      "GET /api/bff/workspaces?limit=1": () => Response.json({ data: [{ id: "mine", type: "personal" }], next_cursor: null }),
      "POST /api/files/upload": () => Response.json({ file_id: "f1" }, { status: 201 }),
      "PUT /api/bff/me/avatar": () => Response.json({ id: "f1" }),
    });
    const onChanged = vi.fn();
    render(
      <PictureEditor noun="photo" name="Ayesha" id={null} kind="person" path="/me/avatar" onSet={setAvatar} onChanged={onChanged} />,
    );
    expect(screen.queryByRole("button", { name: "Remove photo" })).toBeNull();
    await userEvent.setup().upload(screen.getByLabelText("Choose a photo"), photo());
    expect(await screen.findByText("Saved.")).toBeTruthy();
    expect(onChanged).toHaveBeenCalledWith("f1");
    expect(calls.at(-1)).toMatchObject({ key: "PUT /api/bff/me/avatar", body: { file_id: "f1" } });
  });

  it("removes a logo", async () => {
    const calls = stubFetch({ "DELETE /api/bff/workspaces/w1/logo": () => new Response(null, { status: 204 }) });
    const onChanged = vi.fn();
    render(
      <PictureEditor
        noun="logo"
        name="Flat"
        id="old"
        kind="workspace"
        path="/workspaces/w1/logo"
        onSet={(file) => setLogo("w1", file)}
        onChanged={onChanged}
      />,
    );
    await userEvent.setup().click(screen.getByRole("button", { name: "Remove logo" }));
    expect(await screen.findByText("Removed.")).toBeTruthy();
    expect(onChanged).toHaveBeenCalledWith(null);
    expect(calls).toHaveLength(1);
  });

  it("says why a file is refused before uploading anything", async () => {
    const calls = stubFetch({});
    render(
      <PictureEditor noun="photo" name="A" id={null} kind="person" path="/me/avatar" onSet={setAvatar} onChanged={vi.fn()} />,
    );
    const user = userEvent.setup({ applyAccept: false });
    await user.upload(screen.getByLabelText("Choose a photo"), new File(["x"], "a.gif", { type: "image/gif" }));
    expect((await screen.findByRole("alert")).textContent).toContain("JPEG, PNG or WEBP");
    expect(calls).toHaveLength(0);
  });
});

describe("ProviderLogo", () => {
  it("shows a logo file that exists, or the short name", () => {
    const codes = "abl alfalah askari bankislami easypaisa faysal hbl hmb jazzcash mcb meezan scb silk soneri ubl".split(" ");
    for (const code of codes) {
      const src = providerLogo(code);
      expect(src).not.toBeNull();
      expect(existsSync(join(process.cwd(), "public", src!))).toBe(true);
    }
    expect(render(<ProviderLogo provider={{ code: "nbp", name: "National Bank of Pakistan" }} />).container.textContent).toBe("NBP");
    expect(render(<ProviderLogo provider={{ code: "new", name: "Brand New Bank" }} />).container.textContent).toBe("BNB");
  });
});

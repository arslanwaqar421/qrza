import { renderHook } from "@testing-library/react-native";

import { fonts, makeStyles, paletteFrom, palettes, tonesFor } from "../src/ui/theme";

const mockScheme = { current: "light" };
jest.mock("react-native/Libraries/Utilities/useColorScheme", () => ({
  __esModule: true,
  default: () => mockScheme.current,
}));

/** WCAG 2 contrast between two #rrggbb colours. */
function contrast(a: string, b: string): number {
  const light = [a, b].map((hex) => {
    const [r, g, bl] = [1, 3, 5].map((at) => {
      const part = parseInt(hex.slice(at, at + 2), 16) / 255;
      return part <= 0.03928 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * bl;
  });
  return (Math.max(...light) + 0.05) / (Math.min(...light) + 0.05);
}

const PAPERS = ["background", "surface"] as const;
const INKS = ["text", "muted", "primary", "danger", "owed", "owe"] as const;

describe.each(["light", "dark"] as const)("the %s colours", (scheme) => {
  const c = palettes[scheme];
  test.each(PAPERS.flatMap((paper) => INKS.map((ink) => [ink, paper] as const)))(
    "%s can be read on the %s",
    (ink, paper) => expect(contrast(c[ink], c[paper])).toBeGreaterThanOrEqual(4.5),
  );
  test("what is written on a button and on a person's colour can be read", () => {
    for (const { fill, ink } of [{ fill: c.button, ink: c.onButton }, ...c.people]) {
      expect(contrast(ink, fill)).toBeGreaterThanOrEqual(4.5);
    }
  });
});

test("five colours make a whole palette, readable whichever are picked", () => {
  const picked = { background: "#FFFBE6", text: "#3A2A10", button: "#F5C400", owed: "#0B6B55", owe: "#A33B00" };
  const c = paletteFrom(picked, "#B3261E");
  expect(c).toMatchObject(picked);
  // A yellow button takes dark words, and links in yellow would be unreadable.
  expect(c.onButton).toBe("#111111");
  expect(c.primary).toBe(picked.text);
  for (const ink of ["muted", "primary", "danger"] as const) {
    for (const paper of PAPERS) expect(contrast(c[ink], c[paper])).toBeGreaterThanOrEqual(4.5);
  }
  // A warning red that can't be read on this paper gives way to the text colour.
  expect(paletteFrom({ ...picked, background: "#7A1010", text: "#FFFFFF" }, "#B3261E").danger).toBe(
    "#FFFFFF",
  );
});

test("styles follow the phone's light or dark setting", async () => {
  const useStyles = makeStyles((colors) => ({ box: { backgroundColor: colors.background } }));
  const { result, rerender } = await renderHook(() => useStyles());
  const first = result.current;
  expect(first.box.backgroundColor).toBe(palettes.light.background);
  mockScheme.current = "dark";
  await rerender({});
  expect(result.current.box.backgroundColor).toBe(palettes.dark.background);
  mockScheme.current = "light";
  await rerender({});
  expect(result.current).toBe(first);
});

test("text styles take the app's font in their weight", async () => {
  const useStyles = makeStyles(() => ({
    plain: { fontSize: 15 },
    strong: { fontSize: 15, fontWeight: "600" },
    title: { fontSize: 24, fontFamily: fonts.title },
    heading: { fontSize: 20, fontWeight: "700" },
    box: { padding: 4 },
  }));
  const { result } = await renderHook(() => useStyles());
  expect(result.current.plain).toEqual({ fontSize: 15, fontFamily: "Figtree_400Regular" });
  // The weight is in the font file: naming it too makes Android fake a bolder one.
  expect(result.current.strong).toEqual({ fontSize: 15, fontFamily: "Figtree_600SemiBold" });
  expect(result.current.title).toEqual({ fontSize: 24, fontFamily: "Gabarito_600SemiBold" });
  expect(result.current.heading).toEqual({ fontSize: 20, fontFamily: "Gabarito_600SemiBold" });
  expect(result.current.box).toEqual({ padding: 4 });
});

test("people side by side don't share a colour, and the signed-in person has their own", () => {
  const tones = tonesFor(["a", "me", "b", "c", "d"], "me");
  expect([...tones]).toEqual([
    ["a", 1],
    ["me", 0],
    ["b", 2],
    ["c", 3],
    ["d", 1],
  ]);
});

import Svg, { Circle, Path } from "react-native-svg";

/** Line icons on a 24 by 24 grid: each a list of paths, and circles as [x, y, radius]. */
const SHAPES = {
  home: ["M4 11l8-7 8 7v8a1 1 0 0 1-1 1h-4v-6H9v6H5a1 1 0 0 1-1-1z"],
  groups: [
    [9, 8, 3.5],
    "M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6",
    "M16 4.8a3.5 3.5 0 0 1 0 6.4M18 14.4c2.1.8 3.5 2.8 3.5 5.6",
  ],
  activity: ["M4 6h16M4 12h16M4 18h10"],
  person: [[12, 8, 4], "M4.5 20.5c.6-4 3.7-6 7.5-6s6.9 2 7.5 6"],
  bell: ["M6 9a6 6 0 0 1 12 0c0 6 2.5 7 2.5 7h-17S6 15 6 9", "M10 20a2.2 2.2 0 0 0 4 0"],
  plus: ["M12 5v14M5 12h14"],
  minus: ["M5 12h14"],
  back: ["M15 5l-7 7 7 7"],
  forward: ["M9 5l7 7-7 7"],
  up: ["M5 15l7-7 7 7"],
  down: ["M5 9l7 7 7-7"],
  close: ["M6 6l12 12M18 6L6 18"],
  more: [
    [5, 12, 1.2],
    [12, 12, 1.2],
    [19, 12, 1.2],
  ],
  check: ["M5 12.5l4.5 4.5L19 7.5"],
  erase: ["M9 5h11v14H9l-6-7zM12.5 9.5l4 5M16.5 9.5l-4 5"],
  mountains: ["M2.5 19l6.5-11 4 6.5 2.5-3.5 6 8z"],
  bowl: [
    "M3 11h18a9 9 0 0 1-6 8.5H9A9 9 0 0 1 3 11z",
    "M9 7.5c0-1.5 1.5-1.5 1.5-3M14 7.5c0-1.5 1.5-1.5 1.5-3",
  ],
  fork: ["M7 3v18M4 3v5a3 3 0 0 0 6 0V3M17 21v-7M17 14c-2 0-2.5-2-2.5-5S16 3 17 3z"],
  car: ["M4 16v-4l2-5h12l2 5v4z", [7.5, 17, 2], [16.5, 17, 2], "M4 12h16"],
  basket: ["M4 10h16l-1.5 9h-13zM8 10l3-6M16 10l-3-6"],
  bed: ["M3 19v-13M3 16h18v3M21 16v-3a3 3 0 0 0-3-3h-7v6", [7, 12, 2]],
  bag: ["M5 8h14l1 12H4zM9 8V7a3 3 0 0 1 6 0v1"],
  bolt: ["M13 3L5 14h6l-1 7 8-11h-6z"],
  ticket: ["M4 7h16v3a2 2 0 0 0 0 4v3H4v-3a2 2 0 0 0 0-4zM14 7v10"],
  heart: ["M12 20s-8-4.8-8-10.5A4.5 4.5 0 0 1 12 7a4.5 4.5 0 0 1 8 2.5C20 15.2 12 20 12 20z"],
  book: ["M12 6c-2-1.5-5-2-8-1.5v13c3-.5 6 0 8 1.5 2-1.5 5-2 8-1.5v-13c-3-.5-6 0-8 1.5zM12 6v13"],
  key: [[8, 15, 4], "M11 12l8-8M16 7l3 3"],
  plane: ["M21 4L3 11l6 3 3 6z M9 14l12-10"],
  wallet: ["M4 7h15a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a2 2 0 0 1 2-2h11v3", [16, 13.5, 1]],
  lock: ["M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3"],
  link: ["M10 14a4 4 0 0 0 6 .4l3-3a4 4 0 0 0-5.7-5.7L12 7M14 10a4 4 0 0 0-6-.4l-3 3a4 4 0 0 0 5.7 5.7L12 17"],
  phone: ["M7 3h10v18H7zM11 18h2"],
  leave: ["M10 4H5v16h5M15 8l4 4-4 4M19 12H9"],
  pause: ["M9 6v12M15 6v12"],
  trash: ["M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13"],
  chart: ["M5 20V11M12 20V4M19 20v-6"],
  settings: ["M4 8h9M19 8h1M4 16h1M11 16h9", [16, 8, 2.6], [8, 16, 2.6]],
  history: ["M4 12a8 8 0 1 0 2.6-5.9L4 8.5M4 4v4.5h4.5M12 8v4.5l3 2"],
  mail: ["M4 6h16v12H4zM4 7l8 6 8-6"],
  swap: ["M4 9h15M15 5l4 4-4 4M20 15H5M9 11l-4 4 4 4"],
  receipt: ["M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6"],
} as const satisfies Record<string, readonly (string | readonly [number, number, number])[]>;

export type IconName = keyof typeof SHAPES;

/** An icon beside words, or in a button with its own label: screen readers skip it. */
export function Icon({
  name,
  color,
  size = 24,
  weight = 1.8,
}: {
  name: IconName;
  color: string;
  size?: number;
  weight?: number;
}) {
  return (
    <Svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke={color}
      strokeWidth={weight}
      strokeLinecap="round"
      strokeLinejoin="round"
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      aria-hidden
    >
      {SHAPES[name].map((shape, index) =>
        typeof shape === "string" ? (
          <Path key={index} d={shape} />
        ) : (
          <Circle key={index} cx={shape[0]} cy={shape[1]} r={shape[2]} />
        ),
      )}
    </Svg>
  );
}

const CATEGORY_ICONS: Record<string, IconName> = {
  "food & dining": "fork",
  groceries: "basket",
  transport: "car",
  accommodation: "bed",
  shopping: "bag",
  utilities: "bolt",
  entertainment: "ticket",
  healthcare: "heart",
  education: "book",
  rent: "key",
  travel: "plane",
};

/** The icon of a system category; a workspace's own category shows a receipt. */
export function categoryIcon(name: string | null): IconName {
  return CATEGORY_ICONS[(name ?? "").toLowerCase()] ?? "receipt";
}

const GROUP_WORDS: [RegExp, IconName][] = [
  [/\b(trip|tour|trek|hike|valley|holiday|vacation|travel)\b/i, "mountains"],
  [/\b(home|house|flat|apartment|rent|room|hostel)\b/i, "home"],
  [/\b(lunch|dinner|food|breakfast|tea|chai|iftar|restaurant|mess)\b/i, "bowl"],
  [/\b(car|fuel|petrol|ride|commute|carpool)\b/i, "car"],
  [/\b(grocery|groceries|shopping)\b/i, "basket"],
];

/** A group without a picture gets an icon its name suggests, else people. */
export function groupIcon(name: string): IconName {
  return GROUP_WORDS.find(([word]) => word.test(name))?.[1] ?? "groups";
}

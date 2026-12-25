/** Months as YYYY-MM and days as YYYY-MM-DD, counted on the calendar alone. Pure. */

const NAMES = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

const pad = (value: number, length = 2) => String(value).padStart(length, "0");

function parts(month: string): [number, number] {
  const [year, number] = month.split("-");
  return [Number(year), Number(number)];
}

export function monthTitle(month: string): string {
  const [year, number] = parts(month);
  return `${NAMES[number - 1]} ${year}`;
}

export function shiftMonth(month: string, by: number): string {
  const [year, number] = parts(month);
  const count = year * 12 + (number - 1) + by;
  return `${pad(Math.floor(count / 12), 4)}-${pad((count % 12) + 1)}`;
}

/** The month's days in weeks from Monday; null where a week has another month's day. */
export function monthGrid(month: string): (string | null)[][] {
  const [year, number] = parts(month);
  const days = new Date(Date.UTC(year, number, 0)).getUTCDate();
  const before = (new Date(Date.UTC(year, number - 1, 1)).getUTCDay() + 6) % 7;
  const cells: (string | null)[] = [
    ...Array<null>(before).fill(null),
    ...Array.from({ length: days }, (_, index) => `${month}-${pad(index + 1)}`),
  ];
  while (cells.length % 7 !== 0) cells.push(null);
  return Array.from({ length: cells.length / 7 }, (_, week) =>
    cells.slice(week * 7, week * 7 + 7),
  );
}

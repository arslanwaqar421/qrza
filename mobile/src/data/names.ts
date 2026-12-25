export const firstName = (name: string) => name.trim().split(/\s+/)[0];

const NAMELESS = "Former participant";

/**
 * What to call each of these people where there is room for one word: their
 * first name, or the rest of it where two share the first ("Muhammad Ali" and
 * "Muhammad Hamza" are Ali and Hamza).
 */
export function shortNames(names: readonly string[]): (name: string) => string {
  const sharing = new Map<string, number>();
  for (const name of new Set(names)) {
    sharing.set(firstName(name), (sharing.get(firstName(name)) ?? 0) + 1);
  }
  return (name) => {
    if (name === NAMELESS) return name;
    const first = firstName(name);
    if ((sharing.get(first) ?? 0) < 2) return first;
    return name.trim().slice(first.length).trim() || first;
  };
}

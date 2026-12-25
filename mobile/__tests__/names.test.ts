import { firstName, shortNames } from "../src/data/names";

test("a first name is the first word", () => {
  expect(firstName("Bilal Ahmed")).toBe("Bilal");
  expect(firstName("  Sana  ")).toBe("Sana");
  expect(firstName("")).toBe("");
});

test("people side by side go by their first name, unless two share it", () => {
  const short = shortNames(["You", "Usman Raza", "Muhammad Ali", "Muhammad Hamza Khan", "Muhammad"]);
  expect(["You", "Usman Raza", "Muhammad Ali", "Muhammad Hamza Khan", "Muhammad"].map(short)).toEqual(
    ["You", "Usman", "Ali", "Hamza Khan", "Muhammad"],
  );
});

test("what stands for people without a name stays whole", () => {
  const short = shortNames(["Former participant", "Former participant", "Usman Raza"]);
  expect(short("Former participant")).toBe("Former participant");
});

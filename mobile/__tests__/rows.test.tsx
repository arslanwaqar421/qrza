import { fireEvent, render, screen } from "@testing-library/react-native";

import { partOfLargest, ReportRow } from "../src/ui/Report";
import { Fact, Row } from "../src/ui/Row";
import { TextButton } from "../src/ui/TextButton";

describe("a row", () => {
  it("opens what it names, and says all it shows", async () => {
    const onPress = jest.fn();
    await render(<Row title="Sana Malik" subtitle="Member" detail="owes you" onPress={onPress} />);
    await fireEvent.press(screen.getByRole("button", { name: "Sana Malik, Member, owes you" }));
    expect(onPress).toHaveBeenCalledTimes(1);
  });

  it("can't be pressed while it is off or busy", async () => {
    const onPress = jest.fn();
    await render(
      <>
        <Row title="Edit profile" icon="person" disabled onPress={onPress} />
        <Row title="Sign out" icon="leave" busy onPress={onPress} />
      </>,
    );
    for (const name of ["Edit profile", "Sign out"]) {
      const row = screen.getByRole("button", { name });
      expect(row).toBeDisabled();
      await fireEvent.press(row);
    }
    expect(screen.getByRole("button", { name: "Sign out" })).toBeBusy();
    expect(onPress).not.toHaveBeenCalled();
  });
});

it("a fact is read as one item, with its note", async () => {
  await render(<Fact label="Left to pay" note="After payments waiting" value="PKR 200" />);
  expect(screen.getByLabelText("Left to pay, After payments waiting, PKR 200")).toBeOnTheScreen();
});

it("a quiet action takes its own label, and stops while it is off", async () => {
  const onPress = jest.fn();
  await render(
    <TextButton title="Edit" accessibilityLabel="Edit JazzCash" disabled onPress={onPress} />,
  );
  const button = screen.getByRole("button", { name: "Edit JazzCash" });
  expect(button).toBeDisabled();
  await fireEvent.press(button);
  expect(onPress).not.toHaveBeenCalled();
});

it("a report line keeps its sentence, whatever its bar shows", async () => {
  await render(
    <ReportRow title="Travel" lines={["PKR 24,000.00"]} label="Travel: all of it." part={2} />,
  );
  expect(screen.getByLabelText("Travel: all of it.")).toBeOnTheScreen();
  expect(screen.getByText("PKR 24,000.00")).toBeOnTheScreen();
});

it("a report bar is measured against the largest of its list", () => {
  const all = ["8000.00", "24000.00", "0.00"];
  expect(all.map((amount) => partOfLargest(amount, all, "PKR"))).toEqual([1 / 3, 1, 0]);
  // Nothing spent, or an amount that can't be read, draws no bar.
  expect(partOfLargest("0.00", ["0.00"], "PKR")).toBe(0);
  expect(partOfLargest("?", all, "PKR")).toBe(0);
});

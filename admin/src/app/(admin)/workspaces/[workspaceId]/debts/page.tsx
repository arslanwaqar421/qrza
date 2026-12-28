"use client";

import { useState } from "react";

import { DebtList } from "./debt-list";
import { MyBalancesCard } from "./my-balances";

export default function DebtsPage() {
  // Counts the payments recorded here, so the list of debts is read again.
  const [round, setRound] = useState(0);
  return (
    <>
      <h1>Debts</h1>
      <MyBalancesCard onRecorded={() => setRound((n) => n + 1)} />
      <DebtList round={round} />
    </>
  );
}

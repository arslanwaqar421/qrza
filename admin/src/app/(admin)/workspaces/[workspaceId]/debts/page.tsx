"use client";

import { DebtList } from "./debt-list";
import { MyBalancesCard } from "./my-balances";

export default function DebtsPage() {
  return (
    <>
      <h2>Your balances</h2>
      <MyBalancesCard />
      <h2>Your debts</h2>
      <DebtList />
    </>
  );
}

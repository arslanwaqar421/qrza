"use client";

import { DebtList } from "./debt-list";
import { MyBalancesCard } from "./my-balances";

export default function DebtsPage() {
  return (
    <>
      <h1>Debts</h1>
      <MyBalancesCard />
      <DebtList />
    </>
  );
}

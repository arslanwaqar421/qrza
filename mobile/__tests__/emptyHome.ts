import type { Home } from "../src/api/home";

/** What `GET /me/home` answers to someone in no group, for tests that only pass by Home. */
export const emptyHome: Home = {
  totals: [{ currency: "PKR", owed_to_me: "0.00", i_owe: "0.00", net: "0.00" }],
  waiting: [],
  groups: [],
};

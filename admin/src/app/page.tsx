import { ApiStatus } from "./api-status";

export default function Home() {
  return (
    <main>
      <h1>QRZA Admin</h1>
      <p className="muted">
        Workspace administration: members, roles, groups, expense oversight, settlement policy,
        audit and reports. Screens arrive with the API endpoints they use.
      </p>
      <ApiStatus />
    </main>
  );
}

/** Grey bars where something is about to be, sized like a list by default. */
export function Loading({ lines = 3 }: { lines?: number }) {
  return (
    <div className="loading" role="status" aria-label="Loading">
      {Array.from({ length: lines }, (_, index) => (
        <span key={index} style={{ width: `${[80, 60, 45][index % 3]}%` }} />
      ))}
    </div>
  );
}

/** The same for a whole page: a heading, a large part and some lines. */
export function PageLoading() {
  return (
    <div className="loading" role="status" aria-label="Loading">
      <span className="title" />
      <span style={{ width: "60%" }} />
      <span className="block" />
      <span style={{ width: "80%" }} />
      <span style={{ width: "45%" }} />
    </div>
  );
}

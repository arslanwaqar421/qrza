import { ApiError, describeError } from "@/lib/client/api";

/**
 * A load or save error, in plain words. When the API said which fields were
 * wrong (a 422's errors list), their messages are listed under it as text.
 */
export function ErrorText({ error }: { error: unknown }) {
  const fieldErrors = error instanceof ApiError ? error.fieldErrors : [];
  if (fieldErrors.length === 0) {
    return (
      <p role="alert" className="fail">
        {describeError(error)}
      </p>
    );
  }
  return (
    <div role="alert" className="fail">
      <p>{describeError(error)}</p>
      <ul>
        {fieldErrors.map((field, index) => (
          <li key={`${field.pointer}:${index}`}>{field.message}</li>
        ))}
      </ul>
    </div>
  );
}

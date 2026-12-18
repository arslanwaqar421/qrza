import { ApiError, describeError } from "@/lib/client/api";

/** The API's per-field message, without pydantic's "Value error, " prefix. */
function fieldMessage(message: string): string {
  return message.replace(/^Value error, /, "");
}

/** A load or save error, in plain words, with the API's field errors when it gave some. */
export function ErrorText({ error }: { error: unknown }) {
  const fields = error instanceof ApiError ? error.fieldErrors : [];
  return (
    <div role="alert" className="fail">
      {describeError(error)}
      {fields.length > 0 && (
        <ul>
          {fields.map((field, index) => (
            <li key={index}>
              {field.pointer ? `${field.pointer}: ` : ""}
              {fieldMessage(field.message)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

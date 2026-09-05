import type { DocumentType } from "../lib/api";

interface Props {
  documentTypes: DocumentType[];
  error: string | null;
  onRetry: () => void;
  onSelect: (documentType: DocumentType) => void;
}

/** Pick the ID type before capturing.
 *
 * This is a step, not a dropdown on the capture screen. The choice changes
 * which fields exist and how they are validated, so it has to be made
 * deliberately and be visible afterwards — a select that defaults to the first
 * entry gets left alone, and a wrong type reads a card against the wrong table.
 */
export function DocumentStep({ documentTypes, error, onRetry, onSelect }: Props) {
  return (
    <section className="picker">
      <div className="picker__inner">
        <h2 className="picker__heading">Which ID is being presented?</h2>
        <p className="picker__lede">
          Pick the type first. It decides which fields are read from the card and
          how each one is checked.
        </p>

        {error && (
          <p className="notice" data-tone="error" role="status">
            {error}{" "}
            <button className="notice__action" onClick={onRetry} type="button">
              Try again
            </button>
          </p>
        )}

        {!error && documentTypes.length === 0 && (
          <p className="picker__loading">Loading ID types…</p>
        )}

        <ul className="picker__list">
          {documentTypes.map((type) => (
            <li key={type.id}>
              <button
                className="doc-card"
                type="button"
                onClick={() => onSelect(type)}
              >
                <span className="doc-card__label">{type.label}</span>
                <span className="doc-card__description">{type.description}</span>
                {/* Naming the fields up front is the honest version of "we know
                    what to look for": it is also what the reviewer will be
                    asked to check afterwards. */}
                <span className="doc-card__fields">
                  {type.fields.map((field) => field.label).join(" · ")}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

import { useMemo, useState } from "react";
import type { ExtractedField, ScanResponse } from "../lib/api";
import { BlockOverlay } from "./BlockOverlay";

// Fields below this are visually flagged and focused first.
const REVIEW_CONFIDENCE_THRESHOLD = 0.85;

const FIELD_LABELS: Record<string, string> = {
  surname: "Surname",
  given_names: "Given names",
  middle_name: "Middle name",
  birthdate: "Date of birth",
  sex: "Sex",
  nationality: "Nationality",
  id_number: "ID number",
  expiry: "Date of expiry",
  address: "Address",
};

const SOURCE_LABELS: Record<string, string> = {
  mrz: "from MRZ",
  barcode: "from barcode",
  ocr: "read from card",
};

function labelFor(name: string): string {
  return FIELD_LABELS[name] ?? name.replace(/_/g, " ");
}

type Attention = "ok" | "flagged" | "missing";

function attentionOf(field: ExtractedField): Attention {
  if (field.value === null) return "missing";
  return field.confidence < REVIEW_CONFIDENCE_THRESHOLD ? "flagged" : "ok";
}

interface Props {
  scan: ScanResponse;
  imageUrl: string;
  onConfirm: (values: Record<string, string>) => void;
  onRetake: () => void;
}

export function ReviewStep({ scan, imageUrl, onConfirm, onRetake }: Props) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      Object.entries(scan.fields).map(([name, field]) => [name, field.value ?? ""]),
    ),
  );
  // Hover outranks focus. Pointing at a field is deliberate and transient, so a
  // reviewer who has one field focused and reaches over to check another should
  // see the one they are pointing at. Keyboard users move no pointer, so
  // nothing is hovered and focus governs for them.
  const [focusedField, setFocusedField] = useState<string | null>(null);
  const [hoveredField, setHoveredField] = useState<string | null>(null);
  const [hoveredBlock, setHoveredBlock] = useState<string | null>(null);

  const entries = useMemo(() => Object.entries(scan.fields), [scan.fields]);

  // The first field wanting attention gets focus, so a reviewer lands on the
  // part that actually needs them rather than the top of the form.
  const firstNeedingAttention = useMemo(
    () => entries.find(([, field]) => attentionOf(field) !== "ok")?.[0] ?? null,
    [entries],
  );

  const needingAttention = entries.filter(
    ([, field]) => attentionOf(field) !== "ok",
  ).length;

  // Field → blocks. Highlighting the label as well as the value is what shows
  // a reviewer *why* a value was picked, not just where it sits.
  const blocksForField = useMemo(() => {
    const map = new Map<string, Set<string>>();
    for (const [name, field] of entries) {
      const ids = new Set(field.block_ids);
      if (field.label_block_id) ids.add(field.label_block_id);
      map.set(name, ids);
    }
    return map;
  }, [entries]);

  // Block → field, for the reverse direction of the same interaction.
  const fieldForBlock = useMemo(() => {
    const map = new Map<string, string>();
    for (const [name, ids] of blocksForField) {
      for (const id of ids) if (!map.has(id)) map.set(id, name);
    }
    return map;
  }, [blocksForField]);

  const activeField =
    hoveredField ??
    focusedField ??
    (hoveredBlock ? (fieldForBlock.get(hoveredBlock) ?? null) : null);

  // Hovering a block lights up its whole field, so the pairing reads both ways.
  const highlighted = activeField
    ? (blocksForField.get(activeField) ?? new Set<string>())
    : hoveredBlock
      ? new Set([hoveredBlock])
      : new Set<string>();

  return (
    <section className="review">
      <div className="review__evidence">
        <BlockOverlay
          imageUrl={imageUrl}
          blocks={scan.blocks}
          activeBlockIds={highlighted}
          onHoverBlock={setHoveredBlock}
        />
        <p className="evidence__caption">
          Hover a field to see where its value came from, or hover a highlighted
          region to find its field.
        </p>
      </div>

      <form
        className="review__form"
        onSubmit={(event) => {
          event.preventDefault();
          onConfirm(values);
        }}
      >
        <h2 className="review__heading">Check the details</h2>
        <p className="review__lede">
          {needingAttention > 0
            ? `${needingAttention} ${needingAttention === 1 ? "field needs" : "fields need"} your attention. Correct anything that does not match the card.`
            : "Everything read cleanly. Correct anything that does not match the card."}
        </p>

        <p className="review__meta">
          <span>{scan.document_type ?? "unknown layout"}</span>
          <span>blur {scan.quality.blur_score.toFixed(0)}</span>
          <span>glare {(scan.quality.glare_ratio * 100).toFixed(2)}%</span>
          <span>{scan.blocks.length} regions</span>
        </p>

        {entries.map(([name, field]) => {
          const attention = attentionOf(field);

          return (
            <label
              className="field"
              key={name}
              data-active={activeField === name}
              onMouseEnter={() => setHoveredField(name)}
              onMouseLeave={() => setHoveredField(null)}
            >
              <span className="field__head">
                <span className="field__label">{labelFor(name)}</span>
                {attention === "ok" ? (
                  <span className="field__badge" data-tone="ok">
                    {SOURCE_LABELS[field.source]} · {Math.round(field.confidence * 100)}%
                  </span>
                ) : (
                  <span className="field__badge" data-tone="flag">
                    {attention === "missing" ? "needs entry" : "check this"}
                  </span>
                )}
              </span>

              <input
                className="field__input"
                value={values[name] ?? ""}
                autoFocus={name === firstNeedingAttention}
                onChange={(event) =>
                  setValues((current) => ({ ...current, [name]: event.target.value }))
                }
                onFocus={() => setFocusedField(name)}
                onBlur={() => setFocusedField(null)}
                placeholder={attention === "missing" ? "Type it from the card" : ""}
                inputMode={name === "birthdate" || name === "expiry" ? "numeric" : "text"}
              />

              {field.warning && (
                <p className="field__help" data-tone="flag">
                  {field.warning}
                </p>
              )}
              {!field.warning && attention === "flagged" && (
                <p className="field__help" data-tone="flag">
                  Read with low confidence — compare it against the card.
                </p>
              )}
            </label>
          );
        })}

        <div className="review__actions">
          {/* Nothing is committed until this is pressed. */}
          <button className="button button--primary" type="submit">
            Confirm details
          </button>
          <button className="button button--quiet" type="button" onClick={onRetake}>
            Scan again
          </button>
        </div>
      </form>
    </section>
  );
}

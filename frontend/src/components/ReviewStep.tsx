import { useMemo, useState } from "react";
import type { DocumentField, DocumentType, ExtractedField, ScanResponse } from "../lib/api";
import { BlockOverlay } from "./BlockOverlay";

// Fields below this are visually flagged and focused first.
const REVIEW_CONFIDENCE_THRESHOLD = 0.85;

const SOURCE_LABELS: Record<string, string> = {
  mrz: "from MRZ",
  barcode: "from barcode",
  ocr: "read from card",
};

// Advisory observations about the document as a whole. Same rule as the
// rejection copy: say what to do about it.
function noteCopy(code: string, documentLabel: string): string {
  if (code === "document_marker_missing") {
    return `This capture does not carry the wording a ${documentLabel} normally shows. Check you picked the right ID type — the fields below were read as a ${documentLabel} either way.`;
  }
  if (code === "back_marker_missing") {
    return `The second capture does not carry the wording the back of a ${documentLabel} shows. Check it is the back of the card and not the front again — its fields were read either way.`;
  }
  if (code === "back_image_rejected") {
    return "The back could not be read clearly, so its fields are blank. Type them from the card, or scan again.";
  }
  if (code === "qr_read") {
    return "The QR code on the back was read. The fields it covers came from it rather than from the print, and cannot have been misread.";
  }
  if (code === "qr_not_found") {
    return "No QR code could be read on the back, so every field was read from the print. Check the values below, or scan the back again with the code fully in frame.";
  }
  if (code === "qr_not_philsys") {
    return "A QR code was read but it is not the one this card carries. Check the second capture is the back of the card itself.";
  }
  if (code === "qr_disagrees_with_print") {
    return "The QR code and the printed text disagree about a field. Both are shown below — the printed value is quoted under the field that differs. Look at the card before accepting either.";
  }
  if (code === "qr_payload_unsigned") {
    return "The QR code carries no issuer signature. A genuine card's does. Treat what it says as unverified and check it against the print.";
  }
  if (code === "qr_value_rejected") {
    return "The QR code was read but one of its values did not make sense for the field it belongs to. That field kept whatever the print gave it.";
  }
  return "Something about this capture was unusual. Check the values carefully.";
}

// Most notes are things to act on. "The QR read cleanly" is the exception: it
// explains where the values came from, and dressing it as a warning would
// train the reviewer to skim past the ones that are.
function noteTone(code: string): "warning" | "info" {
  return code === "qr_read" ? "info" : "warning";
}

// "ok" is read-and-trusted, "flagged" is read-but-doubtful, "missing" is a
// required field with nothing in it, and "optional" is a blank the card is
// allowed not to carry. Only the middle two ask anything of the reviewer.
type Attention = "ok" | "flagged" | "missing" | "optional";

function attentionOf(field: ExtractedField, spec: DocumentField): Attention {
  if (field.value === null) return spec.required ? "missing" : "optional";
  return field.confidence < REVIEW_CONFIDENCE_THRESHOLD ? "flagged" : "ok";
}

function wantsAttention(attention: Attention): boolean {
  return attention === "missing" || attention === "flagged";
}

interface Props {
  documentType: DocumentType;
  scan: ScanResponse;
  imageUrl: string;
  /** The second capture, for types that have one and were not skipped. */
  backImageUrl: string | null;
  onConfirm: (values: Record<string, string>) => void;
  onRetake: () => void;
}

export function ReviewStep({
  documentType,
  scan,
  imageUrl,
  backImageUrl,
  onConfirm,
  onRetake,
}: Props) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      documentType.fields.map((spec) => [
        spec.name,
        scan.fields[spec.name]?.value ?? "",
      ]),
    ),
  );
  // Hover outranks focus. Pointing at a field is deliberate and transient, so a
  // reviewer who has one field focused and reaches over to check another should
  // see the one they are pointing at. Keyboard users move no pointer, so
  // nothing is hovered and focus governs for them.
  const [focusedField, setFocusedField] = useState<string | null>(null);
  const [hoveredField, setHoveredField] = useState<string | null>(null);
  const [hoveredBlock, setHoveredBlock] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  // One list over both captures. Block ids are distinct across the pair, so a
  // single highlight set drives both overlays without any disambiguation.
  const allBlocks = useMemo(
    () => [
      ...scan.blocks.map((block) => ({ block, side: "front" as const })),
      ...scan.back_blocks.map((block) => ({ block, side: "back" as const })),
    ],
    [scan.blocks, scan.back_blocks],
  );

  const labelByName = useMemo(
    () => new Map(documentType.fields.map((spec) => [spec.name, spec.label])),
    [documentType.fields],
  );

  // Field order comes from the document type, not from the response object: the
  // catalog serves one canonical order for every type, so a record read off a
  // licence is laid out the same way as one read off a PhilID. It is not the
  // order the card prints, so a field can sit beside one that was photographed
  // on the other face — which is why each one says which capture it came from.
  const entries = useMemo(
    () =>
      documentType.fields
        .map((spec) => [spec, scan.fields[spec.name]] as const)
        .filter((pair): pair is readonly [DocumentField, ExtractedField] =>
          Boolean(pair[1]),
        ),
    [documentType.fields, scan.fields],
  );

  // The first field wanting attention gets focus, so a reviewer lands on the
  // part that actually needs them rather than the top of the form.
  const firstNeedingAttention = useMemo(
    () =>
      entries.find(([spec, field]) => wantsAttention(attentionOf(field, spec)))?.[0]
        .name ?? null,
    [entries],
  );

  const needingAttention = entries.filter(([spec, field]) =>
    wantsAttention(attentionOf(field, spec)),
  ).length;

  // Field → blocks. Highlighting the label as well as the value is what shows
  // a reviewer *why* a value was picked, not just where it sits.
  const blocksForField = useMemo(() => {
    const map = new Map<string, Set<string>>();
    for (const [spec, field] of entries) {
      const ids = new Set(field.block_ids);
      if (field.label_block_id) ids.add(field.label_block_id);
      map.set(spec.name, ids);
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
        {backImageUrl && <p className="evidence__side">Front</p>}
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

        {/* The second capture, drawn the same way. A field reads off one side or
            the other, so hovering it lights up whichever image holds it. */}
        {backImageUrl && (
          <>
            <p className="evidence__side">Back</p>
            <BlockOverlay
              imageUrl={backImageUrl}
              blocks={scan.back_blocks}
              activeBlockIds={highlighted}
              onHoverBlock={setHoveredBlock}
            />
            {/* Served with the type, not written here: how much of the back
                is actually read is different for every card. */}
            {documentType.back_caption && (
              <p className="evidence__caption">{documentType.back_caption}</p>
            )}
          </>
        )}
      </div>

      <form
        className="review__form"
        onSubmit={(event) => {
          event.preventDefault();
          onConfirm(values);
        }}
      >
        <h2 className="review__heading">Check the {documentType.label}</h2>
        <p className="review__lede">
          {needingAttention > 0
            ? `${needingAttention} ${needingAttention === 1 ? "field needs" : "fields need"} your attention. Correct anything that does not match the card.`
            : "Everything read cleanly. Correct anything that does not match the card."}
        </p>

        {scan.notes.map((code) => (
          <p className="notice notice--inline" data-tone={noteTone(code)} role="status" key={code}>
            {noteCopy(code, documentType.label)}
          </p>
        ))}

        <p className="review__meta">
          <span>{scan.document_label}</span>
          <span>{scan.layout ?? "unknown layout"}</span>
          <span>blur {scan.quality.blur_score.toFixed(0)}</span>
          <span>glare {(scan.quality.glare_ratio * 100).toFixed(2)}%</span>
          {scan.back_quality && (
            <span>
              back blur {scan.back_quality.blur_score.toFixed(0)} · glare{" "}
              {(scan.back_quality.glare_ratio * 100).toFixed(2)}%
            </span>
          )}
          <span>{allBlocks.length} regions</span>
        </p>

        {entries.map(([spec, field]) => {
          const name = spec.name;
          const attention = attentionOf(field, spec);

          return (
            <label
              className="field"
              key={name}
              data-active={activeField === name}
              onMouseEnter={() => setHoveredField(name)}
              onMouseLeave={() => setHoveredField(null)}
            >
              <span className="field__head">
                <span className="field__label">{spec.label}</span>
                {/* Only worth saying when there are two photographs to confuse. */}
                {documentType.has_back && spec.side === "back" && (
                  <span className="field__side">back</span>
                )}
                {attention === "ok" ? (
                  <span className="field__badge" data-tone="ok">
                    {SOURCE_LABELS[field.source]} · {Math.round(field.confidence * 100)}%
                  </span>
                ) : attention === "optional" ? (
                  // Plenty of genuine cards leave these blank, so a blank one
                  // is not something to send a reviewer hunting for.
                  <span className="field__badge" data-tone="quiet">
                    optional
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
                placeholder={
                  attention === "missing"
                    ? (spec.hint ?? "Type it from the card")
                    : attention === "optional"
                      ? "Leave blank if the card does not show it"
                      : ""
                }
                inputMode={name === "birthdate" || name === "expiry" ? "numeric" : "text"}
              />

              {field.warning && attention !== "optional" && (
                <p className="field__help" data-tone="flag">
                  {field.warning}
                </p>
              )}
              {!field.warning && attention === "flagged" && (
                <p className="field__help" data-tone="flag">
                  Read with low confidence — compare it against the card.
                </p>
              )}
              {/* The expected shape, where the type guarantees one. Shown once
                  the value is in doubt, not as permanent chrome. */}
              {spec.hint && attention === "flagged" && (
                <p className="field__help">Expected: {spec.hint}</p>
              )}
            </label>
          );
        })}

        {/* Every region the recogniser returned, whether or not a field claimed
            it. This is the answer to "the text is clearly on the card, so why
            is the field empty?" — a row with no field beside it was read fine
            but reached by no anchor, which separates a recognition failure from
            an anchoring one. */}
        <details className="raw" open>
          <summary className="raw__summary">
            Raw text · {allBlocks.length}{" "}
            {allBlocks.length === 1 ? "region" : "regions"}
          </summary>

          <div className="raw__head">
            <p className="raw__lede">
              In reading order. Hover a row to find it on the image. Rows with no
              field name were read but not used by any label.
            </p>
            <button
              className="raw__copy"
              type="button"
              onClick={async () => {
                await navigator.clipboard.writeText(
                  allBlocks.map(({ block }) => block.text).join("\n"),
                );
                setCopied(true);
                window.setTimeout(() => setCopied(false), 1500);
              }}
            >
              {copied ? "copied" : "copy"}
            </button>
          </div>

          <ol className="raw__list">
            {allBlocks.map(({ block, side }) => {
              const usedBy = fieldForBlock.get(block.id);
              return (
                <li
                  className="raw__row"
                  key={block.id}
                  data-active={highlighted.has(block.id)}
                  onMouseEnter={() => setHoveredBlock(block.id)}
                  onMouseLeave={() => setHoveredBlock(null)}
                >
                  <span className="raw__text">{block.text}</span>
                  <span className="raw__meta">
                    {backImageUrl && <>{side} · </>}
                    {/* Position matters here: the common anchoring failure is a
                        value sitting further from its label than the geometry
                        tolerances allow, and that is only visible as numbers. */}
                    {Math.round(block.score * 100)}% · {block.box.x.toFixed(2)},
                    {block.box.y.toFixed(2)}
                    {usedBy && (
                      <>
                        {" · "}
                        <span className="raw__used">
                          {labelByName.get(usedBy) ?? usedBy}
                        </span>
                      </>
                    )}
                  </span>
                </li>
              );
            })}
          </ol>

          {allBlocks.length === 0 && (
            <p className="raw__empty">
              Nothing was recognised in this capture at all.
            </p>
          )}
        </details>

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

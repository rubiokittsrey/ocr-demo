import { useCallback, useEffect, useRef, useState } from "react";
import { CaptureStep } from "./components/CaptureStep";
import { DocumentStep } from "./components/DocumentStep";
import { ReviewStep } from "./components/ReviewStep";
import {
  fetchDocumentTypes,
  isReady,
  scan as postScan,
  ScanError,
  type DocumentType,
  type ScanResponse,
  type Side,
} from "./lib/api";

/** A frame that has been taken but not yet sent. */
interface Captured {
  blob: Blob;
  url: string;
}

// Four states is a useState union, not a store. Every step past the first
// carries the chosen document type, because nothing downstream is meaningful
// without it — which is exactly why it is in the type rather than beside it.
//
// The capture step carries the side it is asking for and the front it may
// already be holding. A two-sided card is captured twice and scanned once, so
// the front has to survive the second capture — including a second capture that
// fails, which must never cost a front that read cleanly.
type State =
  | { step: "select" }
  | {
      step: "capture";
      documentType: DocumentType;
      side: Side;
      front: Captured | null;
      notice: Notice | null;
    }
  | { step: "processing"; documentType: DocumentType }
  | {
      step: "review";
      documentType: DocumentType;
      scan: ScanResponse;
      imageUrl: string;
      backImageUrl: string | null;
    }
  | { step: "confirmed"; documentType: DocumentType; values: Record<string, string> };

interface Notice {
  tone: "warning" | "error";
  message: string;
}

// Say what to do about it. Never show a raw metric.
const REJECTION_COPY: Record<string, string> = {
  image_too_blurry: "Too blurry to read. Hold steadier and try again.",
  too_much_glare:
    "Glare is hiding part of the card. Tilt it away from the light and try again.",
};

function rejectionNotice(reasons: string[]): Notice {
  const parts = reasons.map(
    (reason) => REJECTION_COPY[reason] ?? "That capture could not be read. Try again.",
  );
  return {
    tone: "warning",
    message: parts.join(" ") || "That capture could not be read. Try again.",
  };
}

export default function App() {
  const [state, setState] = useState<State>({ step: "select" });
  const [documentTypes, setDocumentTypes] = useState<DocumentType[]>([]);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [serviceUp, setServiceUp] = useState<boolean | null>(null);
  // Both captures' object URLs, so neither leaks when the run restarts.
  const imageUrlsRef = useRef<string[]>([]);
  const [catalogAttempt, setCatalogAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    isReady().then((ready) => !cancelled && setServiceUp(ready));
    return () => {
      cancelled = true;
    };
  }, [state.step]);

  // The catalog is the source of truth for which types exist and which fields
  // each carries, so it is loaded once and everything downstream reads it.
  useEffect(() => {
    const controller = new AbortController();
    setCatalogError(null);
    fetchDocumentTypes(controller.signal)
      .then((catalog) => setDocumentTypes(catalog.document_types))
      .catch((error) => {
        if (error instanceof DOMException && error.name === "AbortError") return;
        setCatalogError(
          error instanceof ScanError
            ? error.message
            : "The list of ID types could not be loaded.",
        );
      });
    return () => controller.abort();
  }, [catalogAttempt]);

  useEffect(
    () => () => {
      for (const url of imageUrlsRef.current) URL.revokeObjectURL(url);
    },
    [],
  );

  const releaseImages = useCallback((keep: string[] = []) => {
    imageUrlsRef.current = imageUrlsRef.current.filter((url) => {
      if (keep.includes(url)) return true;
      URL.revokeObjectURL(url);
      return false;
    });
  }, []);

  function handleCaptured(
    documentType: DocumentType,
    side: Side,
    front: Captured | null,
    image: Blob,
    previewUrl: string,
  ) {
    imageUrlsRef.current.push(previewUrl);
    const captured: Captured = { blob: image, url: previewUrl };

    // The front of a two-sided card is not scanned on its own: asking for the
    // back first and sending both together is what makes one ID one record.
    if (side === "front" && documentType.has_back) {
      setState({
        step: "capture",
        documentType,
        side: "back",
        front: captured,
        notice: null,
      });
      return;
    }

    const pair =
      side === "back" ? { front: front as Captured, back: captured } : { front: captured, back: null };
    void runScan(documentType, pair.front, pair.back);
  }

  async function runScan(
    documentType: DocumentType,
    front: Captured,
    back: Captured | null,
  ) {
    setState({ step: "processing", documentType });

    try {
      const result = await postScan(front.blob, documentType.id, back?.blob ?? null);

      if (result.status === "rejected") {
        // A rejected frame costs nothing and tells the client what to re-prompt
        // for, so go straight back to capture with the specific reason.
        releaseImages();
        setState({
          step: "capture",
          documentType,
          side: "front",
          front: null,
          notice: rejectionNotice(result.quality.reasons),
        });
        return;
      }

      // The back failed its own gates. The front is fine and stays captured —
      // only the second frame is asked for again, and it can be skipped.
      if (back && result.notes.includes("back_image_rejected")) {
        releaseImages([front.url]);
        setState({
          step: "capture",
          documentType,
          side: "back",
          front,
          notice: rejectionNotice(result.back_quality?.reasons ?? []),
        });
        return;
      }

      setState({
        step: "review",
        documentType,
        scan: result,
        imageUrl: front.url,
        backImageUrl: back?.url ?? null,
      });
    } catch (error) {
      releaseImages();
      setState({
        step: "capture",
        documentType,
        side: "front",
        front: null,
        notice: {
          tone: "error",
          message:
            error instanceof ScanError
              ? error.message
              : "Something went wrong sending that image. Try again.",
        },
      });
    }
  }

  function changeDocumentType() {
    releaseImages();
    setState({ step: "select" });
  }

  const activeDocument = state.step === "select" ? null : state.documentType;

  return (
    <div className="app">
      <header className="app__bar">
        <h1 className="app__title">ID scanning prototype</h1>
        <p className="app__subtitle">Speeds up data entry. Does not replace it.</p>

        {/* The chosen type stays visible for the whole run. A reviewer who
            picked wrong should be able to see that without re-deriving it from
            the fields on screen. */}
        {activeDocument && (
          <p className="app__document">
            <span className="app__document-label">{activeDocument.label}</span>
            <button className="app__change" type="button" onClick={changeDocumentType}>
              change
            </button>
          </p>
        )}

        <span
          className="app__status"
          data-state={serviceUp === false ? "down" : "up"}
          title="OCR service readiness"
        >
          {serviceUp === null
            ? "checking service…"
            : serviceUp
              ? "service ready"
              : "service unreachable"}
        </span>
      </header>

      {state.step === "select" && (
        <DocumentStep
          documentTypes={documentTypes}
          error={catalogError}
          onRetry={() => setCatalogAttempt((n) => n + 1)}
          onSelect={(documentType) =>
            setState({
              step: "capture",
              documentType,
              side: "front",
              front: null,
              notice: null,
            })
          }
        />
      )}

      {state.step === "capture" && (
        <CaptureStep
          documentType={state.documentType}
          side={state.side}
          notice={state.notice}
          onCaptured={(image, previewUrl) =>
            handleCaptured(
              state.documentType,
              state.side,
              state.front,
              image,
              previewUrl,
            )
          }
          onSkip={
            state.side === "back" && state.front
              ? () => void runScan(state.documentType, state.front as Captured, null)
              : undefined
          }
        />
      )}

      {state.step === "processing" && (
        <section className="processing">
          <div>
            <p>Reading the {state.documentType.label}…</p>
            <div className="processing__bar" />
          </div>
        </section>
      )}

      {state.step === "review" && (
        <ReviewStep
          documentType={state.documentType}
          scan={state.scan}
          imageUrl={state.imageUrl}
          backImageUrl={state.backImageUrl}
          onConfirm={(values) => {
            releaseImages();
            setState({ step: "confirmed", documentType: state.documentType, values });
          }}
          onRetake={() => {
            releaseImages();
            setState({
              step: "capture",
              documentType: state.documentType,
              side: "front",
              front: null,
              notice: null,
            });
          }}
        />
      )}

      {state.step === "confirmed" && (
        <section className="confirmed">
          <div className="confirmed__inner">
            <h2>Details confirmed</h2>
            <p className="review__lede">
              This prototype stops here. In the production flow these values go to
              Express for persistence — the image itself is not retained.
            </p>

            <div className="confirmed__list">
              {state.documentType.fields.map((field) => {
                const value = state.values[field.name] ?? "";
                return (
                  <div className="confirmed__row" key={field.name}>
                    <span className="confirmed__key">{field.label}</span>
                    <span className="confirmed__value" data-empty={value === ""}>
                      {value === "" ? "not provided" : value}
                    </span>
                  </div>
                );
              })}
            </div>

            <div className="confirmed__actions">
              <button
                className="button button--primary"
                onClick={() =>
                  setState({
                    step: "capture",
                    documentType: state.documentType,
                    side: "front",
                    front: null,
                    notice: null,
                  })
                }
              >
                Scan another {state.documentType.label}
              </button>
              <button
                className="button button--quiet"
                type="button"
                onClick={changeDocumentType}
              >
                Scan a different ID type
              </button>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}

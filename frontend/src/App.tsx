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
} from "./lib/api";

// Four states is a useState union, not a store. Every step past the first
// carries the chosen document type, because nothing downstream is meaningful
// without it — which is exactly why it is in the type rather than beside it.
type State =
  | { step: "select" }
  | { step: "capture"; documentType: DocumentType; notice: Notice | null }
  | { step: "processing"; documentType: DocumentType }
  | {
      step: "review";
      documentType: DocumentType;
      scan: ScanResponse;
      imageUrl: string;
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
  const imageUrlRef = useRef<string | null>(null);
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
      if (imageUrlRef.current) URL.revokeObjectURL(imageUrlRef.current);
    },
    [],
  );

  const releaseImage = useCallback(() => {
    if (imageUrlRef.current) {
      URL.revokeObjectURL(imageUrlRef.current);
      imageUrlRef.current = null;
    }
  }, []);

  async function handleCaptured(
    documentType: DocumentType,
    image: Blob,
    previewUrl: string,
  ) {
    releaseImage();
    imageUrlRef.current = previewUrl;
    setState({ step: "processing", documentType });

    try {
      const result = await postScan(image, documentType.id);

      if (result.status === "rejected") {
        // A rejected frame costs nothing and tells the client what to re-prompt
        // for, so go straight back to capture with the specific reason.
        releaseImage();
        setState({
          step: "capture",
          documentType,
          notice: rejectionNotice(result.quality.reasons),
        });
        return;
      }

      setState({ step: "review", documentType, scan: result, imageUrl: previewUrl });
    } catch (error) {
      releaseImage();
      setState({
        step: "capture",
        documentType,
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
    releaseImage();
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
            setState({ step: "capture", documentType, notice: null })
          }
        />
      )}

      {state.step === "capture" && (
        <CaptureStep
          documentType={state.documentType}
          notice={state.notice}
          onCaptured={(image, previewUrl) =>
            handleCaptured(state.documentType, image, previewUrl)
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
          onConfirm={(values) => {
            releaseImage();
            setState({ step: "confirmed", documentType: state.documentType, values });
          }}
          onRetake={() => {
            releaseImage();
            setState({ step: "capture", documentType: state.documentType, notice: null });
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
                  setState({ step: "capture", documentType: state.documentType, notice: null })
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

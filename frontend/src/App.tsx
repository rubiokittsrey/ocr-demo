import { useEffect, useRef, useState } from "react";
import { CaptureStep } from "./components/CaptureStep";
import { ReviewStep } from "./components/ReviewStep";
import { isReady, scan as postScan, ScanError, type ScanResponse } from "./lib/api";

// Three states is a useState union, not a store.
type State =
  | { step: "capture"; notice: Notice | null }
  | { step: "processing" }
  | { step: "review"; scan: ScanResponse; imageUrl: string }
  | { step: "confirmed"; values: Record<string, string> };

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

export default function App() {
  const [state, setState] = useState<State>({ step: "capture", notice: null });
  const [serviceUp, setServiceUp] = useState<boolean | null>(null);
  const imageUrlRef = useRef<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    isReady().then((ready) => !cancelled && setServiceUp(ready));
    return () => {
      cancelled = true;
    };
  }, [state.step]);

  useEffect(
    () => () => {
      if (imageUrlRef.current) URL.revokeObjectURL(imageUrlRef.current);
    },
    [],
  );

  function releaseImage() {
    if (imageUrlRef.current) {
      URL.revokeObjectURL(imageUrlRef.current);
      imageUrlRef.current = null;
    }
  }

  async function handleCaptured(image: Blob, previewUrl: string) {
    releaseImage();
    imageUrlRef.current = previewUrl;
    setState({ step: "processing" });

    try {
      const result = await postScan(image);

      if (result.status === "rejected") {
        // A rejected frame costs nothing and tells the client what to re-prompt
        // for, so go straight back to capture with the specific reason.
        releaseImage();
        setState({ step: "capture", notice: rejectionNotice(result.quality.reasons) });
        return;
      }

      setState({ step: "review", scan: result, imageUrl: previewUrl });
    } catch (error) {
      releaseImage();
      setState({
        step: "capture",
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

  return (
    <div className="app">
      <header className="app__bar">
        <h1 className="app__title">ID scanning prototype</h1>
        <p className="app__subtitle">Speeds up data entry. Does not replace it.</p>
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

      {state.step === "capture" && (
        <CaptureStep notice={state.notice} onCaptured={handleCaptured} />
      )}

      {state.step === "processing" && (
        <section className="processing">
          <div>
            <p>Reading the card…</p>
            <div className="processing__bar" />
          </div>
        </section>
      )}

      {state.step === "review" && (
        <ReviewStep
          scan={state.scan}
          imageUrl={state.imageUrl}
          onConfirm={(values) => {
            releaseImage();
            setState({ step: "confirmed", values });
          }}
          onRetake={() => {
            releaseImage();
            setState({ step: "capture", notice: null });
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
              {Object.entries(state.values).map(([name, value]) => (
                <div className="confirmed__row" key={name}>
                  <span className="confirmed__key">
                    {FIELD_LABELS[name] ?? name.replace(/_/g, " ")}
                  </span>
                  <span className="confirmed__value" data-empty={value === ""}>
                    {value === "" ? "not provided" : value}
                  </span>
                </div>
              ))}
            </div>

            <button
              className="button button--primary"
              onClick={() => setState({ step: "capture", notice: null })}
            >
              Scan another
            </button>
          </div>
        </section>
      )}
    </div>
  );
}

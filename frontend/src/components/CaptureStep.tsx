import { useEffect, useRef, useState } from "react";
import type { DocumentType, Side } from "../lib/api";
import { fileToJpeg, startCamera, videoFrameToJpeg } from "../lib/capture";

interface Props {
  documentType: DocumentType;
  /** Which face this capture is for. Types without a back only ever see "front". */
  side: Side;
  notice: { tone: "warning" | "error"; message: string } | null;
  onCaptured: (image: Blob, previewUrl: string) => void;
  /** Offered on the back only: a card whose back will not scan must not be
   *  able to block a front that already read cleanly. */
  onSkip?: () => void;
}

export function CaptureStep({
  documentType,
  side,
  notice,
  onCaptured,
  onSkip,
}: Props) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const stopRef = useRef<(() => void) | null>(null);
  const [live, setLive] = useState(false);
  const [cameraError, setCameraError] = useState<string | null>(null);

  useEffect(() => () => stopRef.current?.(), []);

  async function openCamera() {
    setCameraError(null);
    try {
      const camera = await startCamera();
      stopRef.current = camera.stop;
      if (videoRef.current) {
        videoRef.current.srcObject = camera.stream;
        await videoRef.current.play();
      }
      setLive(true);
    } catch (error) {
      handleCameraFailure(error);
    }
  }

  function handleCameraFailure(error: unknown) {
    const message =
      error instanceof DOMException && error.name === "NotAllowedError"
        ? "Camera access was blocked. Allow it in your browser, or choose a photo instead."
        : error instanceof Error
          ? error.message
          : "The camera could not be opened. Choose a photo instead.";
    setCameraError(message);
    setLive(false);
  }

  function emit(blob: Blob) {
    stopRef.current?.();
    stopRef.current = null;
    setLive(false);
    onCaptured(blob, URL.createObjectURL(blob));
  }

  async function takeFrame() {
    if (!videoRef.current) return;
    try {
      emit(await videoFrameToJpeg(videoRef.current));
    } catch (error) {
      handleCameraFailure(error);
    }
  }

  async function chooseFile(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    try {
      emit(await fileToJpeg(file));
    } catch {
      setCameraError("That file could not be read as an image. Try another.");
    }
  }

  return (
    <section className="capture">
      <p className="capture__target">
        {documentType.has_back ? (
          <>
            Capturing the <strong>{side}</strong> of a {documentType.label}
            <span className="capture__progress">
              {side === "front" ? "1 of 2" : "2 of 2"}
            </span>
          </>
        ) : (
          <>
            Capturing a <strong>{documentType.label}</strong>
          </>
        )}
      </p>

      {notice && (
        <p className="notice" data-tone={notice.tone} role="status">
          {notice.message}
        </p>
      )}
      {cameraError && (
        <p className="notice" data-tone="error" role="status">
          {cameraError}
        </p>
      )}

      <div className="capture__frame">
        <video
          ref={videoRef}
          className="capture__video"
          playsInline
          muted
          hidden={!live}
        />
        {live ? (
          <div className="capture__guide" />
        ) : (
          <p className="capture__idle">
            Place the ID on a flat, evenly lit surface. Fill the frame with the card
            and keep it square to the camera.
            {/* Per-type framing advice: which part of this card has to be legible
                is not the same question for every ID. */}
            {(side === "back" ? documentType.back_guidance : documentType.guidance) && (
              <>
                <br />
                <br />
                {side === "back" ? documentType.back_guidance : documentType.guidance}
              </>
            )}
          </p>
        )}
      </div>

      <div className="capture__actions">
        {live ? (
          <button className="button button--primary" onClick={takeFrame}>
            Take photo
          </button>
        ) : (
          <button className="button button--secondary" onClick={openCamera}>
            Use camera
          </button>
        )}

        {/* Equal weight, not a fallback link: on a phone this opens the native
            camera, which has autofocus, HDR, and a flash. */}
        <span className="button button--primary file-button">
          Choose photo
          <input
            type="file"
            accept="image/*"
            capture="environment"
            onChange={chooseFile}
            aria-label="Choose a photo of the ID"
          />
        </span>
      </div>

      {onSkip && (
        <button className="button button--quiet" type="button" onClick={onSkip}>
          Skip the back
        </button>
      )}

      <p className="capture__hint">
        Every scan is checked by a person before anything is saved. Nothing is stored
        until you confirm the details.
      </p>
    </section>
  );
}

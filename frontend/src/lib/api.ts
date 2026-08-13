// Typed from the same shapes as the pydantic models in backend/app/schemas.py.
// If one side changes, change both.

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
  /** Four corners, normalised 0–1, clockwise from top-left. */
  polygon: [number, number][];
}

export interface TextBlock {
  id: string;
  text: string;
  score: number;
  box: Box;
}

export interface Quality {
  blur_score: number;
  glare_ratio: number;
  width: number;
  height: number;
  passed: boolean;
  reasons: string[];
}

export type FieldSource = "ocr" | "mrz" | "barcode";

export interface ExtractedField {
  value: string | null;
  confidence: number;
  source: FieldSource;
  warning: string | null;
  block_ids: string[];
  label_block_id: string | null;
}

export interface ScanResponse {
  status: "ok" | "rejected";
  quality: Quality;
  blocks: TextBlock[];
  fields: Record<string, ExtractedField>;
  document_type: string | null;
  timing_ms: Record<string, number>;
}

const BASE_URL = import.meta.env.VITE_OCR_BASE_URL ?? "http://localhost:8000";

// Prototype only. React calls FastAPI directly here, so the shared secret sits
// in the bundle — acceptable because the service is local and unreachable from
// anywhere else. In production the call path is React → Express → FastAPI, and
// Express holds this token. The header stays either way so the contract does
// not change when Express is inserted.
const SERVICE_TOKEN = import.meta.env.VITE_OCR_SERVICE_TOKEN ?? "dev-secret";

export class ScanError extends Error {}

export async function scan(image: Blob, signal?: AbortSignal): Promise<ScanResponse> {
  const body = new FormData();
  body.append("file", image, "capture.jpg");

  let response: Response;
  try {
    response = await fetch(`${BASE_URL}/v1/scan`, {
      method: "POST",
      headers: { "X-Service-Token": SERVICE_TOKEN },
      body,
      signal,
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ScanError(
      "Could not reach the scanning service. Check that it is running on " +
        `${BASE_URL} and try again.`,
    );
  }

  if (response.status === 401) {
    throw new ScanError("The scanning service rejected this client's token.");
  }
  if (response.status === 413) {
    throw new ScanError("That image is too large to send. Try capturing again.");
  }
  if (response.status === 503) {
    throw new ScanError("The scanning service is still starting up. Try again shortly.");
  }
  if (!response.ok) {
    throw new ScanError("The scan could not be completed. Try again.");
  }

  return (await response.json()) as ScanResponse;
}

export async function isReady(): Promise<boolean> {
  try {
    const response = await fetch(`${BASE_URL}/readyz`);
    return response.ok;
  } catch {
    return false;
  }
}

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

/** Which capture a value came from. A card with a back is two photographs. */
export type Side = "front" | "back";

export interface ExtractedField {
  value: string | null;
  confidence: number;
  source: FieldSource;
  warning: string | null;
  block_ids: string[];
  label_block_id: string | null;
  /** The capture this was read from; block_ids index that side's blocks. */
  side: Side;
}

export interface ScanResponse {
  status: "ok" | "rejected";
  quality: Quality;
  /** Null unless a back was sent. A failed back never rejects the scan. */
  back_quality: Quality | null;
  blocks: TextBlock[];
  back_blocks: TextBlock[];
  fields: Record<string, ExtractedField>;
  /** The type the reviewer declared before capturing. */
  document_type: string;
  document_label: string;
  /** How the values were read: "mrz_td3" | "mrz_td1" | "stacked" | "labels". */
  layout: string | null;
  /** Advisory codes about the document as a whole, e.g. document_marker_missing. */
  notes: string[];
  timing_ms: Record<string, number>;
}

export interface DocumentField {
  name: string;
  label: string;
  required: boolean;
  hint: string | null;
  side: Side;
}

export interface DocumentType {
  id: string;
  label: string;
  description: string;
  guidance: string | null;
  /** Whether this type is captured twice. Drives the second capture step. */
  has_back: boolean;
  back_guidance: string | null;
  /** What to say under the second capture once it is taken. */
  back_caption: string | null;
  fields: DocumentField[];
}

export interface DocumentCatalog {
  document_types: DocumentType[];
  default_id: string;
}

const BASE_URL = import.meta.env.VITE_OCR_BASE_URL ?? "http://localhost:8000";

// Prototype only. React calls FastAPI directly here, so the shared secret sits
// in the bundle — acceptable because the service is local and unreachable from
// anywhere else. In production the call path is React → Express → FastAPI, and
// Express holds this token. The header stays either way so the contract does
// not change when Express is inserted.
const SERVICE_TOKEN = import.meta.env.VITE_OCR_SERVICE_TOKEN ?? "dev-secret";

export class ScanError extends Error {}

export async function scan(
  image: Blob,
  documentType: string,
  back?: Blob | null,
  signal?: AbortSignal,
): Promise<ScanResponse> {
  const body = new FormData();
  body.append("file", image, "capture.jpg");
  // The declared type decides which field table extraction reads against, so
  // it travels with the image rather than being inferred from it.
  body.append("document_type", documentType);
  // Both faces go in one request and come back as one record. A type with a
  // back can still be scanned without one — the fields arrive empty and say so.
  if (back) body.append("file_back", back, "capture-back.jpg");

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
  if (response.status === 400) {
    // Almost certainly a stale document type — the client bundle is older than
    // the service. Reloading picks up the current catalog.
    throw new ScanError(
      "The service did not recognise that ID type. Reload the page and try again.",
    );
  }
  if (!response.ok) {
    throw new ScanError("The scan could not be completed. Try again.");
  }

  return (await response.json()) as ScanResponse;
}

/** The ID types the service can read, and the fields each one carries.
 *
 * Fetched rather than hardcoded here: field names, labels, and order have to
 * agree with what extraction returns, and two hand-maintained copies of that
 * list will not stay in agreement.
 */
export async function fetchDocumentTypes(
  signal?: AbortSignal,
): Promise<DocumentCatalog> {
  let response: Response;
  try {
    response = await fetch(`${BASE_URL}/v1/document-types`, {
      headers: { "X-Service-Token": SERVICE_TOKEN },
      signal,
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ScanError(
      `Could not reach the scanning service on ${BASE_URL}. Check that it is running.`,
    );
  }

  if (response.status === 401) {
    throw new ScanError("The scanning service rejected this client's token.");
  }
  if (!response.ok) {
    throw new ScanError("The list of ID types could not be loaded.");
  }

  return (await response.json()) as DocumentCatalog;
}

export async function isReady(): Promise<boolean> {
  try {
    const response = await fetch(`${BASE_URL}/readyz`);
    return response.ok;
  } catch {
    return false;
  }
}

// Client-side image prep. A 12 MP original is ~4 MB and buys nothing: on
// mobile data that is several seconds of upload for worse latency and no
// accuracy gain. The server clamps to 2000px anyway.

const MAX_LONG_EDGE = 1600;
const JPEG_QUALITY = 0.8;

function targetSize(width: number, height: number): [number, number] {
  const longEdge = Math.max(width, height);
  if (longEdge <= MAX_LONG_EDGE) return [width, height];
  const scale = MAX_LONG_EDGE / longEdge;
  return [Math.round(width * scale), Math.round(height * scale)];
}

function toJpeg(source: CanvasImageSource, width: number, height: number): Promise<Blob> {
  const [w, h] = targetSize(width, height);

  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;

  const context = canvas.getContext("2d");
  if (!context) throw new Error("could not get a 2d canvas context");
  context.drawImage(source, 0, 0, w, h);

  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => (blob ? resolve(blob) : reject(new Error("canvas encoding failed"))),
      "image/jpeg",
      JPEG_QUALITY,
    );
  });
}

/**
 * Prepare a file chosen from disk or the native camera.
 *
 * `imageOrientation: "from-image"` bakes EXIF rotation into the pixels, so the
 * upload arrives upright. The server handles EXIF too — iOS uploads are
 * routinely rotated and only one of the two needs to win.
 */
export async function fileToJpeg(file: File): Promise<Blob> {
  const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  try {
    return await toJpeg(bitmap, bitmap.width, bitmap.height);
  } finally {
    bitmap.close();
  }
}

/** Grab the current frame from a live <video> preview. */
export function videoFrameToJpeg(video: HTMLVideoElement): Promise<Blob> {
  const { videoWidth, videoHeight } = video;
  if (!videoWidth || !videoHeight) {
    throw new Error("the camera preview is not ready yet");
  }
  return toJpeg(video, videoWidth, videoHeight);
}

export interface CameraStream {
  stream: MediaStream;
  stop: () => void;
}

export async function startCamera(): Promise<CameraStream> {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("This browser cannot open a camera. Use Choose photo instead.");
  }

  const stream = await navigator.mediaDevices.getUserMedia({
    // Rear camera on a phone. Note that torch is unavailable on iOS Safari and
    // focusMode is barely supported anywhere, which is part of why the file
    // input is offered with equal weight.
    video: {
      facingMode: { ideal: "environment" },
      width: { ideal: 1920 },
      height: { ideal: 1080 },
    },
    audio: false,
  });

  return {
    stream,
    stop: () => stream.getTracks().forEach((track) => track.stop()),
  };
}

import type { TextBlock } from "../lib/api";

interface Props {
  imageUrl: string;
  blocks: TextBlock[];
  activeBlockIds: Set<string>;
  onHoverBlock: (blockId: string | null) => void;
}

/**
 * The captured image with detected blocks drawn over it.
 *
 * The viewBox is the unit square and the polygons arrive normalised 0–1, so no
 * measurement of the rendered size is needed — this is exactly why the API
 * returns 0–1 coordinates. `preserveAspectRatio="none"` lets the square stretch
 * to whatever box the image occupies; `vectorEffect` keeps strokes from
 * stretching with it.
 */
export function BlockOverlay({
  imageUrl,
  blocks,
  activeBlockIds,
  onHoverBlock,
}: Props) {
  return (
    <div className="evidence">
      <img className="evidence__image" src={imageUrl} alt="The ID document you captured" />
      <svg
        className="evidence__overlay"
        viewBox="0 0 1 1"
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        {blocks.map((block) => (
          <polygon
            key={block.id}
            className="block"
            data-active={activeBlockIds.has(block.id)}
            vectorEffect="non-scaling-stroke"
            points={block.box.polygon.map(([x, y]) => `${x},${y}`).join(" ")}
            onMouseEnter={() => onHoverBlock(block.id)}
            onMouseLeave={() => onHoverBlock(null)}
          >
            <title>{`${block.text} (${Math.round(block.score * 100)}%)`}</title>
          </polygon>
        ))}
      </svg>
    </div>
  );
}

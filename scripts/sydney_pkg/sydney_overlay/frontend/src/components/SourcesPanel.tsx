import React from "react";

export type SydneySource = {
  id: string;
  text: string;
  score?: number;
  collection?: string;
  metadata?: Record<string, unknown>;
};

type Props = {
  sources: SydneySource[];
  defaultOpen?: boolean;
};

export const SourcesPanel: React.FC<Props> = ({ sources, defaultOpen = false }) => {
  if (!sources?.length) return null;

  return (
    <details className="sydney-sources-panel" open={defaultOpen}>
      <summary>
        Sources ({sources.length})
      </summary>
      <ul>
        {sources.map((source) => (
          <li key={source.id}>
            <strong>{source.id}</strong>
            {typeof source.score === "number" && (
              <span className="sydney-source-score">
                {" "}
                · relevance {source.score.toFixed(3)}
              </span>
            )}
            <p>{source.text}</p>
          </li>
        ))}
      </ul>
    </details>
  );
};

export default SourcesPanel;

import React from "react";

export type SydneyQueryPlan = {
  original?: string;
  normalized?: string;
  keywords?: string[];
  expansions?: string[];
};

type Props = {
  queryPlan?: SydneyQueryPlan | null;
};

export const RetrievalDebugPanel: React.FC<Props> = ({ queryPlan }) => {
  if (!queryPlan) return null;

  return (
    <details className="sydney-retrieval-debug">
      <summary>Retrieval details</summary>
      <dl>
        <dt>Normalized query</dt>
        <dd>{queryPlan.normalized || "—"}</dd>
        <dt>Keywords</dt>
        <dd>{queryPlan.keywords?.join(", ") || "—"}</dd>
        <dt>Expansions</dt>
        <dd>
          <ul>
            {(queryPlan.expansions || []).map((expansion, index) => (
              <li key={index}>{expansion}</li>
            ))}
          </ul>
        </dd>
      </dl>
    </details>
  );
};

export default RetrievalDebugPanel;

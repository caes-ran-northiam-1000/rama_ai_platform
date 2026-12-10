import React from "react";

export type SydneyConflict = {
  source_a: string;
  source_b: string;
  shared_terms?: string[];
  disagreement_signal?: boolean;
  severity?: "info" | "review";
};

type Props = {
  conflicts: SydneyConflict[];
};

export const ConflictNotice: React.FC<Props> = ({ conflicts }) => {
  if (!conflicts?.length) return null;

  return (
    <div
      className="sydney-conflict-notice"
      role="note"
      aria-live="polite"
    >
      <strong>Possible source disagreement</strong>
      <p>
        These sources overlap but may not agree. Review the original records
        before treating either claim as settled.
      </p>
      <ul>
        {conflicts.map((conflict, index) => (
          <li key={`${conflict.source_a}-${conflict.source_b}-${index}`}>
            <code>{conflict.source_a}</code> and <code>{conflict.source_b}</code>
            {conflict.disagreement_signal ? " show a disagreement signal." : " overlap substantially."}
          </li>
        ))}
      </ul>
    </div>
  );
};

export default ConflictNotice;

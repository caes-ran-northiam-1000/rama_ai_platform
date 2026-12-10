import React from "react";
import SourcesPanel from "../../components/SourcesPanel";
import ConflictNotice from "../../components/ConflictNotice";
import RetrievalDebugPanel from "../../components/RetrievalDebugPanel";
import type { SydneyRetrievalResponse } from "../../lib/sydneyApi";

type Props = {
  message: {
    role: "user" | "assistant";
    content: string;
    sydney?: SydneyRetrievalResponse | null;
  };
};

export const ChatMessageSources: React.FC<Props> = ({ message }) => {
  if (message.role !== "assistant" || !message.sydney) return null;

  return (
    <div className="sydney-message-extras">
      <RetrievalDebugPanel queryPlan={message.sydney.query_plan} />
      <SourcesPanel sources={message.sydney.records} />
      <ConflictNotice conflicts={message.sydney.conflicts} />
    </div>
  );
};

export default ChatMessageSources;

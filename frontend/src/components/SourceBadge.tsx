import { FileText, KanbanSquare, MessageSquare } from "lucide-react";
import { formatSourceLabel } from "../utils/sanitize";

export function SourceIcon({
  sourceType,
  className = "h-4 w-4",
}: {
  sourceType: string;
  className?: string;
}) {
  switch (sourceType) {
    case "github":
      return <FileText className={className} aria-hidden="true" />;
    case "teams":
      return <MessageSquare className={className} aria-hidden="true" />;
    case "jira":
      return <KanbanSquare className={className} aria-hidden="true" />;
    default:
      return <FileText className={className} aria-hidden="true" />;
  }
}

export function SourceBadge({ sourceType }: { sourceType: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded border border-emerald-800/20 bg-emerald-900/10 px-2 py-0.5 text-xs font-medium text-emerald-950">
      <SourceIcon sourceType={sourceType} className="h-3.5 w-3.5 text-emerald-800" />
      <span>{formatSourceLabel(sourceType)}</span>
    </span>
  );
}

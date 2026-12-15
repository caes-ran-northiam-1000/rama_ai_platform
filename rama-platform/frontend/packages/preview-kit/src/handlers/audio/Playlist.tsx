export interface PlaylistItem {
  id: string;
  title: string;
  detail?: string;
}

export interface PlaylistProps {
  items: readonly PlaylistItem[];
  activeId: string | null;
  onSelect: (id: string) => void;
  label?: string;
}

/** Small accessible playlist for applications that compose multiple AudioPlayer instances. */
export function Playlist({ items, activeId, onSelect, label = "Playlist" }: PlaylistProps) {
  return (
    <ol aria-label={label} style={{ listStyle: "none", margin: 0, padding: 0 }}>
      {items.map((item, index) => (
        <li key={item.id}>
          <button
            type="button"
            aria-current={activeId === item.id ? "true" : undefined}
            onClick={() => onSelect(item.id)}
            style={{ display: "flex", width: "100%", gap: 12, textAlign: "left" }}
          >
            <span aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
            <span>{item.title}{item.detail ? ` · ${item.detail}` : ""}</span>
          </button>
        </li>
      ))}
    </ol>
  );
}

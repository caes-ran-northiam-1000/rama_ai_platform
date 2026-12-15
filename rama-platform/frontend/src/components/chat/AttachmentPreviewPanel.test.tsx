import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AttachmentPreviewPanel from "./AttachmentPreviewPanel";
import type { MessageAttachment } from "../../types";

const mocks = vi.hoisted(() => ({
  close: vi.fn(),
  getAttachment: vi.fn(),
  paneProps: [] as Array<Record<string, unknown>>,
  state: {
    dark: false,
    previewAttachment: null as MessageAttachment | null,
  },
}));

vi.mock("../../lib/store/AppStore", () => ({
  useAppActions: () => ({ closeAttachmentPreview: mocks.close }),
  useAppState: (selector: (state: typeof mocks.state) => unknown) => selector(mocks.state),
}));

vi.mock("../../lib/api/client", () => ({
  api: {
    chat: {
      getAttachment: mocks.getAttachment,
      attachmentContentUrl: (id: string) => `/api/chat/attachments/${id}/content`,
    },
  },
}));

// Heavy viewers are replaced with fakes. The real session and time helpers are reused, so the
// panel's wiring is exercised rather than mocked away.
vi.mock("preview-kit", async () => {
  const React = await import("react");
  const session = await import("../../../packages/preview-kit/src/core/viewerSession");
  const time = await import("../../../packages/preview-kit/src/utils/time");
  return {
    createViewerSession: session.createViewerSession,
    useViewerSession: session.useViewerSession,
    formatTime: time.formatTime,
    parseTime: time.parseTime,
    formatBytes: (bytes: number) => `${bytes} B`,
    PreviewPane: (props: Record<string, unknown>) => {
      const source = props.source as { url?: string; name?: string };
      mocks.paneProps.push(props);
      return React.createElement("div", {
        "data-testid": "preview-kit-pane",
        "data-source-url": source?.url,
        "data-source-name": source?.name,
        "data-theme": props.theme,
      });
    },
    ViewerControlsBar: () => null,
  };
});

vi.mock("../common/Icon", () => ({ default: () => null }));

const notes: MessageAttachment = { id: "attachment-1", name: "notes.md", media_type: "text/markdown", size: 1536 };
const pdf: MessageAttachment = { id: "pdf-1", name: "report.pdf", media_type: "application/pdf", size: 4096 };

function openAttachment(attachment: MessageAttachment) {
  mocks.state.previewAttachment = attachment;
  mocks.getAttachment.mockResolvedValue(attachment);
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.paneProps.length = 0;
  mocks.state.dark = false;
  openAttachment(notes);
});

describe("AttachmentPreviewPanel", () => {
  it("opens as a non-modal complementary region, with no backdrop to block the chat", async () => {
    render(<AttachmentPreviewPanel />);
    expect(screen.getByRole("complementary", { name: "notes.md" })).toBeTruthy();
    // The only close control is the header button; the old full-screen backdrop is gone
    expect(screen.getAllByRole("button", { name: "Close attachment preview" })).toHaveLength(1);
    await waitFor(() => expect(mocks.getAttachment).toHaveBeenCalledWith("attachment-1"));
  });

  it("hands the source and theme to the library viewer", async () => {
    render(<AttachmentPreviewPanel />);
    const pane = screen.getByTestId("preview-kit-pane");
    expect(pane.getAttribute("data-source-url")).toBe("/api/chat/attachments/attachment-1/content");
    expect(pane.getAttribute("data-source-name")).toBe("notes.md");
    expect(pane.getAttribute("data-theme")).toBe("light");
    expect(screen.getByRole("link", { name: "Download" }).getAttribute("href"))
      .toBe("/api/chat/attachments/attachment-1/content");
  });

  it("uses external controls and passes companion components by handler id", () => {
    render(<AttachmentPreviewPanel />);
    const props = mocks.paneProps.at(-1)!;
    expect(props.companions).toHaveProperty("video");
    expect((props.session as { placement: string }).placement).toBe("external");
  });

  it("closes from the button", () => {
    render(<AttachmentPreviewPanel />);
    fireEvent.click(screen.getByRole("button", { name: "Close attachment preview" }));
    expect(mocks.close).toHaveBeenCalledTimes(1);
  });

  it("closes on Escape when focus is in the panel", async () => {
    render(<AttachmentPreviewPanel />);
    const panel = screen.getByRole("complementary", { name: "notes.md" });
    fireEvent.keyDown(panel, { key: "Escape" });
    expect(mocks.close).toHaveBeenCalledTimes(1);
  });

  it("does not close on Escape from inside a text field, which uses it for its own purposes", () => {
    render(
      <>
        <AttachmentPreviewPanel />
      </>,
    );
    const input = document.createElement("input");
    screen.getByRole("complementary").appendChild(input);
    fireEvent.keyDown(input, { key: "Escape" });
    expect(mocks.close).not.toHaveBeenCalled();
  });

  it("moves focus into the panel on open and returns it to the opener on close", () => {
    const opener = document.createElement("button");
    opener.textContent = "Open attachment";
    document.body.appendChild(opener);
    opener.focus();

    const { rerender } = render(<AttachmentPreviewPanel />);
    expect(document.activeElement).toBe(screen.getByRole("complementary", { name: "notes.md" }));

    act(() => {
      mocks.state.previewAttachment = null;
    });
    rerender(<AttachmentPreviewPanel />);
    expect(document.activeElement).toBe(opener);
    opener.remove();
  });

  it("ignores a slow response for an attachment the person has already moved past", async () => {
    let resolveFirst!: (value: MessageAttachment) => void;
    mocks.getAttachment.mockImplementationOnce(
      () => new Promise<MessageAttachment>((resolve) => { resolveFirst = resolve; }),
    );
    const { rerender } = render(<AttachmentPreviewPanel />);

    openAttachment(pdf);
    rerender(<AttachmentPreviewPanel />);
    await waitFor(() => expect(screen.getByRole("heading", { name: "report.pdf" })).toBeTruthy());

    await act(async () => {
      resolveFirst({ ...notes, name: "stale-name.md" });
    });
    expect(screen.queryByText("stale-name.md")).toBeNull();
    expect(screen.getByRole("heading", { name: "report.pdf" })).toBeTruthy();
  });

  it("offers 'ask Claude' for a file and sends a context payload", async () => {
    const onAskClaude = vi.fn();
    render(<AttachmentPreviewPanel onAskClaude={onAskClaude} />);
    fireEvent.click(screen.getByRole("button", { name: "Ask about this" }));
    await waitFor(() => expect(onAskClaude).toHaveBeenCalledTimes(1));
    const payload = onAskClaude.mock.calls[0]![0];
    expect(payload.attachmentIds).toEqual(["attachment-1"]);
    expect(payload.text).toContain("notes.md");
  });

  it("hides 'ask Claude' when the host does not support it", () => {
    render(<AttachmentPreviewPanel />);
    expect(screen.queryByRole("button", { name: "Ask about this" })).toBeNull();
  });

  it("lists other conversation attachments for comparison, and not the open one", () => {
    render(<AttachmentPreviewPanel conversationAttachments={[notes, pdf]} />);
    const select = screen.getByRole("combobox", { name: "Compare with" });
    const options = Array.from(select.querySelectorAll("option")).map((o) => o.textContent);
    expect(options).toEqual(["Compare with…", "report.pdf"]);
  });

  it("switches to the comparison view when a second attachment is chosen", async () => {
    globalThis.fetch = vi.fn(async () => new Response("same")) as unknown as typeof fetch;
    const other: MessageAttachment = { id: "n2", name: "other.md", media_type: "text/markdown", size: 5 };
    render(<AttachmentPreviewPanel conversationAttachments={[notes, other]} />);
    fireEvent.change(screen.getByRole("combobox", { name: "Compare with" }), { target: { value: "n2" } });
    expect(screen.getByRole("region", { name: "Compare attachments" })).toBeTruthy();
    expect(screen.queryByTestId("preview-kit-pane")).toBeNull();
  });
});

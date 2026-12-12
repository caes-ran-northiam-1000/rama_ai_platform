/** Groups whose content is never displayed. */
const DESTINATIONS = new Set([
  "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header", "footer",
  "headerl", "headerr", "footerl", "footerr", "filetbl", "listtable", "listoverridetable",
  "rsidtbl", "generator", "xmlnstbl", "themedata", "colorschememapping", "latentstyles",
  "datastore", "fldinst", "bkmkstart", "bkmkend",
]);

interface FormatState {
  bold: boolean;
  italic: boolean;
  underline: boolean;
  /** Inside a group whose content is skipped. */
  ignore: boolean;
}

const CONTROL_WORD = /\\([a-zA-Z]+)(-?\d+)? ?/y;

/** Converts RTF text to a basic HTML paragraph structure. Input must be decoded text. */
export function rtfToHtml(input: string): string {
  const out: string[] = [];
  const stack: FormatState[] = [];
  let state: FormatState = { bold: false, italic: false, underline: false, ignore: false };
  /** Characters still to skip after a \u escape (set by \uc). */
  let skip = 0;
  let uc = 1;
  let i = 0;

  // Buffer adjacent characters with the same formatting so a word is emitted
  // as one semantic element (<b>word</b>), rather than one tag per character.
  let pendingText = "";
  let pendingFormat: Pick<FormatState, "bold" | "italic" | "underline"> | null = null;

  const flushText = () => {
    if (!pendingText || !pendingFormat) return;
    let text = escapeHtml(pendingText);
    if (pendingFormat.underline) text = `<u>${text}</u>`;
    if (pendingFormat.italic) text = `<i>${text}</i>`;
    if (pendingFormat.bold) text = `<b>${text}</b>`;
    out.push(text);
    pendingText = "";
    pendingFormat = null;
  };

  const emit = (text: string) => {
    if (state.ignore || text.length === 0) return;
    const nextFormat = {
      bold: state.bold,
      italic: state.italic,
      underline: state.underline,
    };
    if (
      pendingFormat &&
      (pendingFormat.bold !== nextFormat.bold ||
        pendingFormat.italic !== nextFormat.italic ||
        pendingFormat.underline !== nextFormat.underline)
    ) {
      flushText();
    }
    pendingFormat ??= nextFormat;
    pendingText += text;
  };

  const takeText = (text: string) => {
    if (skip > 0) {
      skip--;
      return;
    }
    emit(text);
  };

  const applyWord = (word: string, param: number | null) => {
    if (state.ignore) return;
    switch (word) {
      case "par":
      case "row":
        flushText();
        out.push("</p><p>");
        break;
      case "line":
        flushText();
        out.push("<br>");
        break;
      case "tab":
        emit("\u2003");
        break;
      case "b":
        flushText();
        state.bold = param !== 0;
        break;
      case "i":
        flushText();
        state.italic = param !== 0;
        break;
      case "ul":
        flushText();
        state.underline = param !== 0;
        break;
      case "ulnone":
        flushText();
        state.underline = false;
        break;
      case "plain":
        flushText();
        state.bold = false;
        state.italic = false;
        state.underline = false;
        break;
      case "uc":
        uc = param ?? 1;
        break;
      case "u": {
        let code = param ?? 0;
        if (code < 0) code += 65536;
        emit(String.fromCharCode(code));
        // The next `uc` characters are fallback text for this Unicode character
        skip = uc;
        break;
      }
      default:
        break;
    }
  };

  while (i < input.length) {
    const c = input.charAt(i);

    if (c === "{") {
      flushText();
      stack.push({ ...state });
      // "{\*\..." and known destinations are not displayed
      const m = /^\{\\(\*?)([a-zA-Z]*)/.exec(input.slice(i, i + 40));
      if (m && (m[1] === "*" || DESTINATIONS.has(m[2] ?? ""))) {
        state.ignore = true;
      }
      i++;
      continue;
    }

    if (c === "}") {
      flushText();
      state = stack.pop() ?? state;
      i++;
      continue;
    }

    if (c === "\\") {
      const next = input.charAt(i + 1);
      if (next === "") break;

      if (next === "\\" || next === "{" || next === "}") {
        takeText(next);
        i += 2;
        continue;
      }
      if (next === "'") {
        const code = parseInt(input.slice(i + 2, i + 4), 16);
        if (!Number.isNaN(code)) takeText(String.fromCharCode(code));
        i += 4;
        continue;
      }
      if (next === "~") {
        takeText("\u00a0");
        i += 2;
        continue;
      }
      if (next === "-" || next === "_" || next === "*") {
        i += 2;
        continue;
      }
      if (/[a-zA-Z]/.test(next)) {
        CONTROL_WORD.lastIndex = i;
        const m = CONTROL_WORD.exec(input);
        if (!m) {
          i += 2;
          continue;
        }
        i = CONTROL_WORD.lastIndex;
        const param = m[2] !== undefined ? parseInt(m[2], 10) : null;
        applyWord(m[1] ?? "", param);
        continue;
      }
      // Other control symbols carry no text
      i += 2;
      continue;
    }

    if (c === "\r" || c === "\n") {
      i++;
      continue;
    }

    takeText(c);
    i++;
  }

  flushText();
  return `<p>${out.join("")}</p>`;
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

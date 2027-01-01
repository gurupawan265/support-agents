// Pure React-element renderer for untrusted text.
// Supports only **bold**, `code`, and shortening 32-char hex IDs with full value in title.
// Never uses dangerouslySetInnerHTML.

const TOKEN_RE = /(\*\*[^*\n]+\*\*|`[^`\n]+`|\b[0-9a-fA-F]{32}\b)/g;
const HEX32_RE = /^[0-9a-fA-F]{32}$/;

function shortenHex(id) {
  return `#${id.slice(0, 8).toUpperCase()}…`;
}

function renderShortHexes(text, keyPrefix) {
  const hexRe = /(\b[0-9a-fA-F]{32}\b)/g;
  const parts = text.split(hexRe);
  return parts.map((part, idx) => {
    if (HEX32_RE.test(part)) {
      return (
        <span key={`${keyPrefix}-h-${idx}`} className="short-id" title={part}>
          {shortenHex(part)}
        </span>
      );
    }
    return part;
  });
}

export function renderSafeText(input) {
  const text = typeof input === 'string' ? input : String(input ?? '');
  if (!text) return null;

  const segments = text.split(TOKEN_RE);
  return segments.map((seg, idx) => {
    if (!seg) return null;
    if (seg.startsWith('**') && seg.endsWith('**') && seg.length > 4) {
      return <strong key={`b-${idx}`}>{renderShortHexes(seg.slice(2, -2), `b-${idx}`)}</strong>;
    }
    if (seg.startsWith('`') && seg.endsWith('`') && seg.length > 2) {
      return <code key={`c-${idx}`}>{renderShortHexes(seg.slice(1, -1), `c-${idx}`)}</code>;
    }
    if (HEX32_RE.test(seg)) {
      return (
        <span key={`h-${idx}`} className="short-id" title={seg}>
          {shortenHex(seg)}
        </span>
      );
    }
    return seg;
  });
}

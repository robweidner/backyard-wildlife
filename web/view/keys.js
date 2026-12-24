// A small keyboard for a touchscreen on the box, which has none of its own.
// It appears only after a finger touched a text field.
import { el } from "./view.js";

const ROWS = ["1234567890", "qwertyuiop", "asdfghjkl-", "zxcvbnm,.'"];

export function touchKeys() {
  let target = null;
  let finger = false;
  const type = (key) => {
    const { selectionStart: from, selectionEnd: to, maxLength } = target;
    if (key === "⌫") target.setRangeText("", from === to ? Math.max(0, from - 1) : from, to, "end");
    else if (maxLength < 0 || target.value.length - (to - from) < maxLength) target.setRangeText(key, from, to, "end");
    target.dispatchEvent(new Event("input", { bubbles: true }));
  };
  const key = (label, work, wide) => {
    const button = el("button", { type: "button", tabindex: "-1", class: wide ? "wide" : "" }, label);
    button.addEventListener("click", work);
    return button;
  };
  const board = el(
    "div",
    { id: "keys", hidden: true, role: "group", "aria-label": "On-screen keyboard" },
    ...ROWS.map((row) => el("div", {}, ...[...row].map((c) => key(c, () => type(c))))),
    el(
      "div",
      {},
      key("Hide", () => (board.hidden = true), true),
      key("Space", () => type(" "), true),
      key("⌫", () => type("⌫"), true),
      key("Enter", () => {
        board.hidden = true;
        target.form?.requestSubmit();
      }, true),
    ),
  );
  // Keep the text field focused while its keys are pressed.
  board.addEventListener("pointerdown", (event) => event.preventDefault());
  board.addEventListener("mousedown", (event) => event.preventDefault());
  document.addEventListener("pointerdown", (event) => (finger = event.pointerType === "touch"), true);
  document.addEventListener("focusin", (event) => {
    const text = event.target.matches("input:not([type=radio])");
    if (text) target = event.target;
    // A dialog covers the rest of the page, so the keys go inside it.
    (event.target.closest("dialog") ?? document.body).append(board);
    board.hidden = !(text && finger);
    if (!board.hidden) target.scrollIntoView({ block: "center" });
  });
}

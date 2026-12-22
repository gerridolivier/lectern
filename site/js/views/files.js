// A course file: download it, or look at a PDF without leaving the page.
import { h } from "../core/dom.js";
import { explain } from "../core/errors.js";
import { canPreviewPdf, downloadFile, previewPdf } from "../core/files.js";

export function fileSize(bytes) {
  if (!(bytes > 0)) return "";
  const [unit, size] = bytes >= 1e6 ? ["megabyte", bytes / 1e6] : bytes >= 1e3 ? ["kilobyte", bytes / 1e3] : ["byte", bytes];
  return new Intl.NumberFormat(undefined, { style: "unit", unit, unitDisplay: unit === "byte" ? "long" : "short", maximumFractionDigits: 1 }).format(size);
}

function fileRow(client, file) {
  const status = h("p", { class: "form-status", role: "alert" });
  const preview = h("div", { class: "preview" });
  const action = (label, busy, work) => {
    const button = h("button", { type: "button", "aria-label": `${label}: ${file.name}`, onclick: async () => {
      button.disabled = true;
      button.textContent = busy;
      status.textContent = "";
      let next = label;
      try {
        next = (await work()) || label;
      } catch (error) {
        status.textContent = explain(error);
      } finally {
        button.disabled = false;
        button.textContent = next;
        button.setAttribute("aria-label", `${next}: ${file.name}`);
      }
    } }, label);
    return button;
  };
  const isPdf = /pdf/i.test(file.mimetype) || /\.pdf$/i.test(file.name);
  return h("li", { class: "file" },
    h("span", { class: "file-name" }, file.name, " ", h("span", { class: "muted" }, fileSize(file.size))),
    isPdf && canPreviewPdf() ? action("Preview", "Opening…", async () => {
      if (preview.firstChild) {
        preview.replaceChildren();
        return "Preview";
      }
      preview.append(await previewPdf(client, file));
      return "Hide";
    }) : null,
    action("Download", "Downloading…", async () => { await downloadFile(client, file); }),
    status, preview);
}

export const fileList = (client, files) =>
  files?.length > 0 ? h("ul", { class: "files" }, files.map((file) => fileRow(client, file))) : null;

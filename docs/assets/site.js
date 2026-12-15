"use strict";
document.querySelectorAll("button[data-copy]").forEach((button) => {
  const source = document.getElementById(button.dataset.copy);
  const status = button.closest(".terminal").querySelector("[role=status]");
  if (!source || !status || !navigator.clipboard || !window.isSecureContext) return;
  button.hidden = false;
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(source.textContent.trim());
      status.textContent = "Commands copied.";
    } catch {
      status.textContent = "Copy unavailable. Select the commands and copy manually.";
    }
  });
});

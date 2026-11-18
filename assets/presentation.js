(() => {
  "use strict";

  const trigger = document.querySelector(".contents-trigger");
  const dialog = document.querySelector("#contents-dialog");
  const closeButton = dialog.querySelector(".contents-close");
  const links = dialog.querySelector(".contents-links");
  const outline = document.querySelector(".section-nav");
  const mobile = window.matchMedia("(max-width: 820px)");
  let previousOverflow = "";

  function closeContents() {
    if (dialog.open) dialog.close();
  }

  trigger.addEventListener("click", () => {
    links.innerHTML = outline.innerHTML;
    previousOverflow = document.body.style.overflow;
    dialog.showModal();
    document.body.style.overflow = "hidden";
    trigger.setAttribute("aria-expanded", "true");
  });
  closeButton.addEventListener("click", closeContents);
  links.addEventListener("click", event => {
    if (event.target.closest("a")) closeContents();
  });
  dialog.addEventListener("click", event => {
    if (event.target !== dialog) return;
    const bounds = dialog.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right ||
        event.clientY < bounds.top || event.clientY > bounds.bottom) closeContents();
  });
  dialog.addEventListener("close", () => {
    document.body.style.overflow = previousOverflow;
    trigger.setAttribute("aria-expanded", "false");
  });
  mobile.addEventListener("change", event => { if (!event.matches) closeContents(); });
  trigger.hidden = false;

})();

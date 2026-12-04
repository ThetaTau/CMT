// National Officers' event photo review (events/photo_review.html): one-click Best Photo and
// inappropriate marks, and a full-size viewer with keyboard shortcuts. Without this script the
// buttons still work as plain form posts and each photo opens in a new tab.
(function () {
  "use strict";

  const grid = document.getElementById("photo-review-grid");
  const dataElement = document.getElementById("photo-review-data");
  const viewerElement = document.getElementById("photo-viewer");
  if (!grid || !dataElement || !viewerElement) {
    return;
  }

  const photos = JSON.parse(dataElement.textContent);
  const cards = Array.from(grid.querySelectorAll(".photo-card"));
  const csrfToken = document.querySelector("#photo-review-form input[name=csrfmiddlewaretoken]").value;
  const viewer = bootstrap.Modal.getOrCreateInstance(viewerElement);
  const part = (name) => viewerElement.querySelector(`[data-viewer="${name}"]`);
  const reasonInput = part("reason");
  const failedMessage = "That was not saved. Reload the page and try again.";
  let current = -1;
  let focusReasonWhenShown = false;

  function nextAction(photo, kind) {
    if (kind === "best") {
      return photo.best ? "not_best" : "best";
    }
    return photo.hidden ? "unhide" : "hide";
  }

  function setPressed(button, pressed, onClass, offClass) {
    button.classList.toggle(onClass, pressed);
    button.classList.toggle(offClass, !pressed);
    button.setAttribute("aria-pressed", pressed ? "true" : "false");
  }

  function paintCard(index) {
    const photo = photos[index];
    const card = cards[index];
    card.classList.toggle("is-best", photo.best);
    card.classList.toggle("is-hidden", photo.hidden);
    card.querySelector('[data-flag="best"]').hidden = !photo.best;
    card.querySelector('[data-flag="hidden"]').hidden = !photo.hidden;
    card.querySelector('[data-flag="reviewed"]').hidden = !photo.reviewed;
    const best = card.querySelector('[data-review="best"]');
    setPressed(best, photo.best, "btn-warning", "btn-outline-warning");
    best.value = nextAction(photo, "best");
    const hide = card.querySelector('[data-review="hidden"]');
    setPressed(hide, photo.hidden, "btn-danger", "btn-outline-danger");
    hide.value = nextAction(photo, "hidden");
  }

  function paintViewer() {
    const photo = photos[current];
    const image = part("image");
    image.src = photo.full;
    image.alt = photo.description;
    const eventLink = part("event");
    eventLink.textContent = photo.event;
    eventLink.href = photo.eventUrl;
    const meta = [photo.chapter, photo.date];
    if (photo.uploadedBy) {
      meta.push(`added by ${photo.uploadedBy}`);
    }
    part("meta").textContent = meta.join(", ");
    part("position").textContent = `${current + 1} of ${photos.length}`;
    part("description").textContent = photo.description;
    part("reviewed").textContent = photo.reviewed || "Not reviewed yet.";
    part("full").href = photo.full;
    reasonInput.value = photo.reason || "";
    reasonInput.readOnly = photo.hidden;
    setPressed(viewerElement.querySelector('[data-viewer-action="best"]'), photo.best, "btn-warning", "btn-outline-warning");
    setPressed(viewerElement.querySelector('[data-viewer-action="hidden"]'), photo.hidden, "btn-danger", "btn-outline-danger");
    viewerElement.querySelector('[data-viewer-step="-1"]').disabled = current === 0;
    viewerElement.querySelector('[data-viewer-step="1"]').disabled = current === photos.length - 1;
    part("error").hidden = true;
    // Fetch the next photo now, so moving on shows it at once.
    if (current + 1 < photos.length) {
      new Image().src = photos[current + 1].full;
    }
  }

  function open(index) {
    current = index;
    paintViewer();
    viewer.show();
  }

  function step(delta) {
    const index = current + delta;
    if (index >= 0 && index < photos.length) {
      current = index;
      paintViewer();
    }
  }

  function showError(index) {
    if (index === current && viewerElement.classList.contains("show")) {
      const error = part("error");
      error.textContent = failedMessage;
      error.hidden = false;
    } else {
      window.alert(failedMessage);
    }
  }

  // The tab badges count the filtered photos; keep them right as photos change.
  function adjustCount(key, change) {
    const badge = document.querySelector(`[data-tab-count="${key}"]`);
    if (badge && change) {
      badge.textContent = String(Number(badge.textContent) + change);
    }
  }

  function adjustCounts(before, after) {
    adjustCount("best", Number(after.best) - Number(before.best));
    adjustCount("hidden", Number(after.hidden) - Number(before.hidden));
    adjustCount("review", Number(!after.reviewed) - Number(!before.reviewed));
  }

  function send(index, action) {
    const photo = photos[index];
    const body = new URLSearchParams({ action: action });
    if (action === "hide" && index === current) {
      body.set("reason", reasonInput.value);
    }
    return fetch(photo.reviewUrl, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "X-CSRFToken": csrfToken,
        "X-Requested-With": "XMLHttpRequest",
        Accept: "application/json",
      },
      body: body,
    })
      .then((response) => {
        if (!response.ok) {
          throw new Error(`HTTP ${response.status}`);
        }
        return response.json();
      })
      .then((state) => {
        adjustCounts(photo, state);
        Object.assign(photo, state);
        paintCard(index);
        if (index === current && viewerElement.classList.contains("show")) {
          paintViewer();
        }
      })
      .catch(() => showError(index));
  }

  grid.addEventListener("click", (clickEvent) => {
    const card = clickEvent.target.closest(".photo-card");
    if (!card) {
      return;
    }
    const index = cards.indexOf(card);
    if (clickEvent.target.closest("[data-photo-open]")) {
      if (clickEvent.ctrlKey || clickEvent.metaKey || clickEvent.shiftKey) {
        return; // let the browser open the photo in a new tab
      }
      clickEvent.preventDefault();
      open(index);
      return;
    }
    const button = clickEvent.target.closest("[data-review]");
    if (!button) {
      return;
    }
    clickEvent.preventDefault();
    if (button.dataset.review === "hidden" && !photos[index].hidden) {
      // Hiding a photo from its chapter deserves a look at it, and a chance to say why.
      focusReasonWhenShown = true;
      open(index);
      return;
    }
    send(index, nextAction(photos[index], button.dataset.review));
  });

  viewerElement.addEventListener("click", (clickEvent) => {
    const stepButton = clickEvent.target.closest("[data-viewer-step]");
    if (stepButton) {
      step(Number(stepButton.dataset.viewerStep));
      return;
    }
    const actionButton = clickEvent.target.closest("[data-viewer-action]");
    if (actionButton) {
      send(current, nextAction(photos[current], actionButton.dataset.viewerAction));
    }
  });

  reasonInput.addEventListener("keydown", (keyEvent) => {
    if (keyEvent.key === "Enter") {
      keyEvent.preventDefault();
      if (!photos[current].hidden) {
        // Back on a button, the arrow keys move on to the next photo again.
        send(current, "hide").then(() => viewerElement.querySelector('[data-viewer-action="hidden"]').focus());
      }
    }
  });

  viewerElement.addEventListener("keydown", (keyEvent) => {
    const typing = keyEvent.target.closest("input:not([readonly]), textarea, select");
    if (typing || keyEvent.altKey || keyEvent.ctrlKey || keyEvent.metaKey) {
      return;
    }
    const key = (keyEvent.key || "").toLowerCase();
    if (key === "arrowleft") {
      step(-1);
    } else if (key === "arrowright") {
      step(1);
    } else if (key === "b") {
      send(current, nextAction(photos[current], "best"));
    } else if (key === "i") {
      if (photos[current].hidden) {
        send(current, "unhide");
      } else {
        reasonInput.focus();
      }
    } else {
      return;
    }
    keyEvent.preventDefault();
  });

  viewerElement.addEventListener("shown.bs.modal", () => {
    if (focusReasonWhenShown) {
      reasonInput.focus();
    }
    focusReasonWhenShown = false;
  });

  viewerElement.addEventListener("hidden.bs.modal", () => {
    // Stop a large photo still downloading, and return to the photo's place in the grid.
    part("image").removeAttribute("src");
    if (current >= 0) {
      cards[current].querySelector("[data-photo-open]").focus({ preventScroll: false });
    }
  });
})();

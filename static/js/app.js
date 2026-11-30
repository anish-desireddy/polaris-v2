/* ODU Research Discovery — small, dependency-free interactions. */
(function () {
  "use strict";

  // Make whole opportunity cards clickable while keeping inner links/buttons usable.
  document.addEventListener("click", function (event) {
    var card = event.target.closest("[data-href]");
    if (!card) return;
    if (event.target.closest("a, button, input, select, textarea, label")) return;
    window.location.href = card.getAttribute("data-href");
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Enter" && event.key !== " ") return;
    var card = event.target.closest("[data-href]");
    if (!card || event.target !== card) return;
    event.preventDefault();
    window.location.href = card.getAttribute("data-href");
  });

  // Live search/filter on the Explore page.
  var form = document.getElementById("explore-form");
  var results = document.getElementById("results");
  var live = form && results;
  if (live) {
    var timer = null;
    var controller = null;
    var countNode = document.getElementById("result-summary");

    function applyFilters(pushState) {
      var params = new URLSearchParams(new FormData(form));
      // Remove empty values so URLs stay readable.
      Array.from(params.keys()).forEach(function (key) {
        if (!params.get(key)) params.delete(key);
      });
      var query = params.toString();
      results.classList.add("results-loading");
      results.setAttribute("aria-busy", "true");
      if (controller) controller.abort();
      controller = new AbortController();

      fetch("/explore/results/?" + query, {
        headers: { "X-Requested-With": "XMLHttpRequest" },
        signal: controller.signal,
      })
        .then(function (response) {
          if (!response.ok) throw new Error("Search failed");
          return response.text();
        })
        .then(function (html) {
          results.innerHTML = html;
          results.classList.remove("results-loading");
          results.setAttribute("aria-busy", "false");
          if (pushState) {
            var newUrl = window.location.pathname + (query ? "?" + query : "");
            window.history.replaceState({}, "", newUrl);
          }
          var count = results.querySelector(".results-count");
          if (count && countNode) countNode.textContent = count.textContent;
        })
        .catch(function (error) {
          if (error.name === "AbortError") return;
          results.classList.remove("results-loading");
          results.removeAttribute("aria-busy");
          // Fall back to a normal submit so the feature still works.
          form.submit();
        });
    }

    function schedule(delay) {
      window.clearTimeout(timer);
      timer = window.setTimeout(function () { applyFilters(true); }, delay);
    }

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      applyFilters(true);
    });
    form.querySelectorAll("input[type='search'], input[name='interest']").forEach(function (input) {
      input.addEventListener("input", function () { schedule(280); });
    });
    form.querySelectorAll("select, input[type='radio']").forEach(function (input) {
      input.addEventListener("change", function () { schedule(40); });
    });
  }

  // Admin scraper console: refresh while a run is active.
  var refreshNode = document.querySelector("[data-auto-refresh]");
  if (refreshNode) {
    var seconds = parseInt(refreshNode.getAttribute("data-auto-refresh"), 10) || 6;
    window.setTimeout(function () { window.location.reload(); }, seconds * 1000);
  }
})();

// Progressive enhancement for the server-rendered Mesh pages.
// "This folder" filters the current list instantly; "Everywhere" is a normal
// form submit handled by the server.

(function () {
    "use strict";

    var list = document.getElementById("directory-list");
    var form = document.getElementById("search-form");
    var input = document.getElementById("search-text");
    var mode = document.getElementById("search-mode");
    var status = document.getElementById("status");
    var openForm = document.getElementById("open-form");

    if (list && form && input && mode) {
        var items = Array.prototype.slice.call(list.children);
        var defaultStatus = status ? status.textContent : "";

        var applyFilter = function () {
            var term = input.value.trim().toLowerCase();

            if (mode.value !== "this" || term === "") {
                items.forEach(function (item) {
                    item.hidden = false;
                });
                if (status) {
                    status.textContent = defaultStatus;
                }
                return;
            }

            var shown = 0;
            items.forEach(function (item) {
                var name = (item.getAttribute("data-name") || "").toLowerCase();
                var hit = name.indexOf(term) !== -1;
                item.hidden = !hit;
                if (hit) {
                    shown += 1;
                }
            });

            if (status) {
                status.textContent = shown + " of " + items.length + " shown";
            }
        };

        input.addEventListener("input", applyFilter);

        mode.addEventListener("change", function () {
            // "Everywhere" needs the server, so filtering only applies locally.
            applyFilter();
            if (mode.value === "all") {
                input.focus();
            }
        });

        input.addEventListener("keydown", function (event) {
            if (event.key === "Escape") {
                input.value = "";
                applyFilter();
            }
        });
    }

    // Ask before running an executable or script: files are launched with the
    // user's own privileges, so a wrong click is expensive.
    if (openForm) {
        openForm.addEventListener("submit", function (event) {
            var button = event.submitter || document.activeElement;
            if (!button || button.getAttribute("data-danger") !== "1") {
                return;
            }
            var name = button.getAttribute("data-name") || button.textContent.trim();
            if (!window.confirm('Run "' + name + '"? Executables and scripts can change your system.')) {
                event.preventDefault();
            }
        });
    }
})();


(function () {
    const STORAGE_KEY = "borrowbuddy-theme";
    const validThemes = ["light", "dark", "system"];

    function getPreference() {
        try {
            const saved = localStorage.getItem(STORAGE_KEY);
            return validThemes.includes(saved) ? saved : "system";
        } catch {
            return "system";
        }
    }

    function applyTheme(preference) {
        const systemDark = window.matchMedia &&
            window.matchMedia("(prefers-color-scheme: dark)").matches;

        const actualTheme = preference === "system"
            ? (systemDark ? "dark" : "light")
            : preference;

        document.documentElement.dataset.theme = actualTheme;
        document.documentElement.dataset.themeChoice = preference;

        document.querySelectorAll(".bb-theme-select").forEach(select => {
            select.value = preference;
        });
    }

    function saveTheme(preference) {
        if (!validThemes.includes(preference)) return;

        try {
            localStorage.setItem(STORAGE_KEY, preference);
        } catch (error) {
            console.warn("Could not save BorrowBuddy theme preference.");
        }

        applyTheme(preference);
    }

    // Apply the saved preference immediately.
    applyTheme(getPreference());

    // Connect all theme selectors on the page.
    document.addEventListener("DOMContentLoaded", function () {
        document.querySelectorAll(".bb-theme-select").forEach(select => {
            select.value = getPreference();

            select.addEventListener("change", function () {
                saveTheme(this.value);
            });
        });
    });

    // Follow device changes while System Default is selected.
    if (window.matchMedia) {
        const systemPreference = window.matchMedia(
            "(prefers-color-scheme: dark)"
        );

        systemPreference.addEventListener("change", function () {
            if (getPreference() === "system") {
                applyTheme("system");
            }
        });
    }
})();

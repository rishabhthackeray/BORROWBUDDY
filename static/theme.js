
(function () {
    "use strict";

    const STORAGE_KEY = "borrowbuddy-theme";
    const VALID_THEMES = ["light", "dark", "system"];

    // Default to System unless a choice exists in this browser session.
    function getPreference() {
        try {
            const savedTheme = sessionStorage.getItem(STORAGE_KEY);

            return VALID_THEMES.includes(savedTheme)
                ? savedTheme
                : "system";
        } catch (error) {
            return "system";
        }
    }

    // Detect the device's current theme.
    function getSystemTheme() {
        return window.matchMedia &&
            window.matchMedia("(prefers-color-scheme: dark)").matches
                ? "dark"
                : "light";
    }

    // Apply the selected theme across the website.
    function applyTheme(preference) {
        const actualTheme = preference === "system"
            ? getSystemTheme()
            : preference;

        document.documentElement.dataset.theme = actualTheme;
        document.documentElement.dataset.themeChoice = preference;

        document.querySelectorAll(".bb-theme-select").forEach(function (select) {
            select.value = preference;
        });
    }

    // Save the selection for the current browser session.
    function saveTheme(preference) {
        if (!VALID_THEMES.includes(preference)) return;

        try {
            sessionStorage.setItem(STORAGE_KEY, preference);
        } catch (error) {
            console.warn("Could not save BorrowBuddy theme preference.");
        }

        applyTheme(preference);
    }

    // Apply the theme immediately.
    applyTheme(getPreference());

    // Connect all theme selectors.
    function initializeThemeSelectors() {
        document.querySelectorAll(".bb-theme-select").forEach(function (select) {
            select.value = getPreference();

            select.addEventListener("change", function () {
                saveTheme(this.value);
            });
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initializeThemeSelectors);
    } else {
        initializeThemeSelectors();
    }

    // Follow device theme changes whenever System is selected.
    if (window.matchMedia) {
        const systemPreference = window.matchMedia(
            "(prefers-color-scheme: dark)"
        );

        function handleSystemChange() {
            if (getPreference() === "system") {
                applyTheme("system");
            }
        }

        if (systemPreference.addEventListener) {
            systemPreference.addEventListener("change", handleSystemChange);
        } else if (systemPreference.addListener) {
            systemPreference.addListener(handleSystemChange);
        }
    }
})();

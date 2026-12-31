
/*
 * BORROWBUDDY THEME CONTROLLER
 * First visit: System Default
 * After tap: Save Light/Dark preference
 */

(() => {
    "use strict";

    const STORAGE_KEY = "borrowbuddy-theme";
    const root = document.documentElement;

    const systemPreference = window.matchMedia(
        "(prefers-color-scheme: dark)"
    );

    function getSystemTheme() {
        return systemPreference.matches ? "dark" : "light";
    }

    function getSavedTheme() {
        try {
            const saved = localStorage.getItem(STORAGE_KEY);
            return saved === "dark" || saved === "light"
                ? saved
                : null;
        } catch (error) {
            return null;
        }
    }

    function updateThemeButton(theme) {
        const button = document.getElementById("bbThemeToggle");
        const icon = document.getElementById("bbThemeToggleIcon");

        if (!button) return;

        const nextTheme = theme === "dark" ? "light" : "dark";

        if (icon) {
            icon.textContent = theme === "dark" ? "☀" : "☾";
        }

        button.setAttribute(
            "aria-label",
            `Switch to ${nextTheme} mode`
        );

        button.setAttribute(
            "title",
            `Switch to ${nextTheme} mode`
        );
    }

    function applyTheme(theme) {
        root.setAttribute("data-theme", theme);
        updateThemeButton(theme);
    }

    // Initial theme: saved choice or system preference
    applyTheme(getSavedTheme() || getSystemTheme());

    // Follow system changes until user manually selects a theme
    function handleSystemChange() {
        if (!getSavedTheme()) {
            applyTheme(getSystemTheme());
        }
    }

    if (systemPreference.addEventListener) {
        systemPreference.addEventListener(
            "change",
            handleSystemChange
        );
    } else {
        systemPreference.addListener(handleSystemChange);
    }

    // Single-tap theme toggle
    document.addEventListener("click", function(event) {

        const button = event.target.closest("#bbThemeToggle");

        if (!button) return;

        const currentTheme =
            root.getAttribute("data-theme") || getSystemTheme();

        const nextTheme =
            currentTheme === "dark" ? "light" : "dark";

        try {
            localStorage.setItem(STORAGE_KEY, nextTheme);
        } catch (error) {
            // Theme still changes even if storage is unavailable.
        }

        applyTheme(nextTheme);
    });

    document.addEventListener("DOMContentLoaded", function() {
        updateThemeButton(
            root.getAttribute("data-theme") || getSystemTheme()
        );
    });

})();

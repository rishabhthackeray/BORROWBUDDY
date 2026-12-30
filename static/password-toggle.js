document.addEventListener("click", function (event) {
    const button = event.target.closest("[data-password-toggle]");

    if (!button) return;

    const wrapper = button.closest(".password-input-wrap");
    const input = wrapper.querySelector("input");

    if (input.type === "password") {
        input.type = "text";
        button.textContent = "🙈";
        button.setAttribute("aria-label", "Hide password");
    } else {
        input.type = "password";
        button.textContent = "👁";
        button.setAttribute("aria-label", "Show password");
    }
});
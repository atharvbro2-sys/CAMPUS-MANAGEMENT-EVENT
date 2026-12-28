/**
 * script.js - Client-side interactivity for Campus Event Registration & Ticketing Hub.
 * Handles mobile menus, alert dismissal, password toggles, poster previews,
 * confirmation prompts, modal dialogs, and single-ticket printing.
 */

document.addEventListener("DOMContentLoaded", () => {
  // 1. Mobile Navigation Toggle (Public Pages)
  const navbar = document.getElementById("mainNavbar");
  const navToggle = document.getElementById("navToggle");
  if (navbar && navToggle) {
    navToggle.addEventListener("click", () => {
      const expanded = navbar.classList.toggle("open");
      navToggle.setAttribute("aria-expanded", expanded ? "true" : "false");
    });
  }

  // 2. Dashboard Sidebar Toggle (Mobile)
  const sidebar = document.getElementById("dashboardSidebar");
  const sidebarToggle = document.getElementById("sidebarToggle");
  const sidebarBackdrop = document.getElementById("sidebarBackdrop");
  const closeSidebar = () => {
    if (sidebar) sidebar.classList.remove("open");
    if (sidebarBackdrop) sidebarBackdrop.classList.remove("open");
  };
  if (sidebar && sidebarToggle) {
    sidebarToggle.addEventListener("click", () => {
      sidebar.classList.toggle("open");
      if (sidebarBackdrop) sidebarBackdrop.classList.toggle("open");
    });
  }
  if (sidebarBackdrop) {
    sidebarBackdrop.addEventListener("click", closeSidebar);
  }

  // 3. Dismissible Flash Alerts + gentle auto-hide for success/info alerts
  document.querySelectorAll(".alert-close").forEach((btn) => {
    btn.addEventListener("click", () => {
      const alertEl = btn.closest(".alert");
      if (alertEl) alertEl.remove();
    });
  });

  document.querySelectorAll(".alert-success, .alert-info").forEach((alertEl) => {
    setTimeout(() => {
      if (alertEl && alertEl.parentElement) {
        alertEl.style.transition = "opacity 0.35s ease";
        alertEl.style.opacity = "0";
        setTimeout(() => alertEl.remove(), 380);
      }
    }, 6500);
  });

  // 4. Password Visibility Toggle
  document.querySelectorAll("[data-toggle-password]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-toggle-password");
      const input = document.getElementById(targetId);
      if (!input) return;
      const isPassword = input.type === "password";
      input.type = isPassword ? "text" : "password";
      btn.setAttribute("aria-label", isPassword ? "Hide password" : "Show password");
      btn.style.color = isPassword ? "#6366f1" : "";
    });
  });

  // 5. Confirmation Prompts for destructive POST forms
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const message = form.getAttribute("data-confirm");
      if (message && !window.confirm(message)) {
        event.preventDefault();
      }
    });
  });

  // 6. Live Event Poster Upload Preview
  const posterInput = document.getElementById("posterInput");
  const posterPreviewImg = document.getElementById("posterPreviewImg");
  const posterPreviewBox = document.getElementById("posterPreviewBox");
  if (posterInput && posterPreviewImg) {
    posterInput.addEventListener("change", () => {
      const file = posterInput.files && posterInput.files[0];
      if (!file) return;
      const allowed = ["image/png", "image/jpeg", "image/webp"];
      if (!allowed.includes(file.type)) {
        alert("Please select a PNG, JPG, JPEG, or WEBP image file.");
        posterInput.value = "";
        return;
      }
      if (file.size > 5 * 1024 * 1024) {
        alert("Poster file must be smaller than 5 MB.");
        posterInput.value = "";
        return;
      }
      const reader = new FileReader();
      reader.onload = (e) => {
        posterPreviewImg.src = e.target.result;
        if (posterPreviewBox) posterPreviewBox.style.display = "block";
      };
      reader.readAsDataURL(file);
    });
  }

  // 7. Generic Modal Open / Close
  document.querySelectorAll("[data-open-modal]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const modal = document.getElementById(btn.getAttribute("data-open-modal"));
      if (modal) modal.classList.add("open");
    });
  });
  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const modal = btn.closest(".modal-backdrop");
      if (modal) modal.classList.remove("open");
    });
  });
  document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) backdrop.classList.remove("open");
    });
  });

  // 8. Signup Password Match Feedback
  const signupForm = document.getElementById("signupForm");
  if (signupForm) {
    signupForm.addEventListener("submit", (e) => {
      const pw = document.getElementById("password");
      const cpw = document.getElementById("confirm_password");
      if (pw && cpw && pw.value !== cpw.value) {
        e.preventDefault();
        alert("Passwords do not match. Please check and try again.");
        cpw.focus();
      }
    });
  }

  // 9. Print Individual Digital Ticket or All Tickets
  document.querySelectorAll("[data-print-ticket]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const card = btn.closest(".ticket-card");
      if (!card) return;
      document.querySelectorAll(".ticket-card").forEach((c) => c.classList.remove("print-target"));
      document.body.classList.remove("print-all");
      card.classList.add("print-target");
      window.print();
      setTimeout(() => card.classList.remove("print-target"), 500);
    });
  });

  const printAllBtn = document.getElementById("printAllTicketsBtn");
  if (printAllBtn) {
    printAllBtn.addEventListener("click", () => {
      document.body.classList.add("print-all");
      window.print();
      setTimeout(() => document.body.classList.remove("print-all"), 500);
    });
  }

  // 10. Copy Ticket Code Button
  document.querySelectorAll("[data-copy-code]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const code = btn.getAttribute("data-copy-code");
      if (!code) return;
      try {
        await navigator.clipboard.writeText(code);
        const orig = btn.textContent;
        btn.textContent = "Copied!";
        setTimeout(() => (btn.textContent = orig), 1500);
      } catch (_err) {
        window.prompt("Copy your ticket ID:", code);
      }
    });
  });
});

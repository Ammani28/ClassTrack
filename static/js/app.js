/* ClassTrack frontend interactivity */

document.addEventListener("DOMContentLoaded", () => {
  // Mobile sidebar drawer
  const sidebar = document.getElementById("ctSidebar");
  const backdrop = document.getElementById("ctBackdrop");
  const toggleBtn = document.getElementById("ctSidebarToggle");

  const closeSidebar = () => {
    if (sidebar) sidebar.classList.remove("open");
    if (backdrop) backdrop.classList.remove("show");
  };

  if (toggleBtn && sidebar && backdrop) {
    toggleBtn.addEventListener("click", () => {
      sidebar.classList.toggle("open");
      backdrop.classList.toggle("show");
    });
    backdrop.addEventListener("click", closeSidebar);
  }

  // Absentees-only attendance form controller
  const attendanceForm = document.getElementById("attendanceForm");
  if (attendanceForm) {
    initAttendanceMarker(attendanceForm);
  }
});

function initAttendanceMarker(form) {
  const checkboxes = Array.from(form.querySelectorAll(".absent-checkbox"));
  const rows = Array.from(form.querySelectorAll(".attendance-row"));
  const totalEl = document.getElementById("statTotalStudents");
  const presentEl = document.getElementById("statPresentCount");
  const absentEl = document.getElementById("statAbsentCount");
  const pctEl = document.getElementById("statAttendancePct");
  const searchInput = document.getElementById("attendanceSearch");
  const clearBtn = document.getElementById("clearSelectionBtn");
  const datePicker = document.getElementById("attendanceDatePicker");
  const openConfirmBtn = document.getElementById("openConfirmSaveBtn");
  const confirmModalEl = document.getElementById("confirmSaveModal");
  const finalSubmitBtn = document.getElementById("finalSubmitBtn");

  // Bulk Attendance Input elements
  const bulkInput = document.getElementById("bulkAbsenteesInput");
  const applyBulkBtn = document.getElementById("applyAbsenteesBtn");
  const applyBulkBtnLabel = document.getElementById("applyBulkBtnLabel");
  const clearBulkBtn = document.getElementById("clearBulkInputBtn");
  const bulkDirtyBadge = document.getElementById("bulkDirtyBadge");
  const bulkModeRadios = Array.from(form.querySelectorAll("input[name='bulkMode']"));
  const bulkActiveModeBadge = document.getElementById("bulkActiveModeBadge");
  const bulkDateNotice = document.getElementById("bulkDateNotice");
  const bulkDateNoticeText = document.getElementById("bulkDateNoticeText");
  const bulkDateSwitchLink = document.getElementById("bulkDateSwitchLink");
  const bulkInvalidAlert = document.getElementById("bulkInvalidAlert");
  const bulkInvalidAlertText = document.getElementById("bulkInvalidAlertText");
  const bulkPreviewTotal = document.getElementById("bulkPreviewTotal");
  const bulkPreviewPresent = document.getElementById("bulkPreviewPresent");
  const bulkPreviewAbsent = document.getElementById("bulkPreviewAbsent");
  const bulkPreviewUnrecognized = document.getElementById("bulkPreviewUnrecognized");
  const bulkPreviewDuplicates = document.getElementById("bulkPreviewDuplicates");
  const bulkApplyStatus = document.getElementById("bulkApplyStatus");
  const bulkFullPreviewSection = document.getElementById("bulkFullPreviewSection");
  const bulkFullPreviewBody = document.getElementById("bulkFullPreviewBody");
  const bulkPreviewRowCount = document.getElementById("bulkPreviewRowCount");
  const bulkPreviewFilterBtns = Array.from(form.querySelectorAll(".bulk-preview-filter"));

  const totalCount = checkboxes.length;
  let lastPreviewRows = [];
  let activePreviewFilter = "ALL";

  function getSelectedBulkMode() {
    const checked = bulkModeRadios.find((r) => r.checked);
    return checked ? checked.value : "ABSENT";
  }

  function setSelectedBulkMode(mode) {
    const normalized = mode === "PRESENT" ? "PRESENT" : "ABSENT";
    bulkModeRadios.forEach((r) => {
      r.checked = r.value === normalized;
    });
    if (bulkActiveModeBadge) {
      if (normalized === "PRESENT") {
        bulkActiveModeBadge.className = "badge bg-success-subtle text-success";
        bulkActiveModeBadge.textContent = "PRESENT Mode";
      } else {
        bulkActiveModeBadge.className = "badge bg-danger-subtle text-danger";
        bulkActiveModeBadge.textContent = "ABSENT Mode";
      }
    }
    if (applyBulkBtnLabel) {
      applyBulkBtnLabel.textContent =
        normalized === "PRESENT" ? "Apply Present List" : "Apply Absentees List";
    }
    if (bulkInput) {
      bulkInput.placeholder =
        normalized === "PRESENT"
          ? "Paste present students' roll numbers here (e.g., 1, 2, 15, LE-01)..."
          : "Paste absent students' roll numbers here, one per line...";
    }
  }

  bulkModeRadios.forEach((radio) => {
    radio.addEventListener("change", () => setSelectedBulkMode(radio.value));
  });

  function renderBadgeList(container, items, emptyText, emptyClass, badgeClass) {
    if (!container) return;
    container.innerHTML = "";
    if (!items || !items.length) {
      container.className = emptyClass;
      container.textContent = emptyText;
      return;
    }
    container.className = "d-flex flex-wrap gap-1 mb-2";
    items.forEach((item) => {
      const span = document.createElement("span");
      span.className = badgeClass;
      span.textContent = item;
      container.appendChild(span);
    });
  }

  function renderFullPreviewTable() {
    if (!bulkFullPreviewSection || !bulkFullPreviewBody) return;
    if (!lastPreviewRows.length) {
      bulkFullPreviewSection.classList.add("d-none");
      return;
    }
    bulkFullPreviewSection.classList.remove("d-none");
    bulkFullPreviewBody.innerHTML = "";
    const filtered = lastPreviewRows.filter((row) =>
      activePreviewFilter === "ALL" ? true : row.status === activePreviewFilter
    );
    if (bulkPreviewRowCount) {
      bulkPreviewRowCount.textContent = String(filtered.length);
    }
    filtered.forEach((row, idx) => {
      const tr = document.createElement("tr");
      if (row.status === "ABSENT") {
        tr.className = "table-danger";
      }
      const tdIdx = document.createElement("td");
      tdIdx.className = "text-muted";
      tdIdx.textContent = String(idx + 1);

      const tdRoll = document.createElement("td");
      tdRoll.className = "fw-semibold";
      tdRoll.textContent = row.roll_number;

      const tdName = document.createElement("td");
      tdName.textContent = row.full_name;

      const tdStatus = document.createElement("td");
      tdStatus.className = "text-center";
      const badge = document.createElement("span");
      badge.className = row.status === "ABSENT" ? "ct-badge-absent" : "ct-badge-present";
      badge.textContent = row.status;
      tdStatus.appendChild(badge);

      tr.append(tdIdx, tdRoll, tdName, tdStatus);
      bulkFullPreviewBody.appendChild(tr);
    });
  }

  bulkPreviewFilterBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      activePreviewFilter = btn.dataset.filter || "ALL";
      bulkPreviewFilterBtns.forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      renderFullPreviewTable();
    });
  });

  function refreshStatsAndRowStyles() {
    let absentCount = 0;
    checkboxes.forEach((cb) => {
      const row = cb.closest(".attendance-row");
      const badge = row ? row.querySelector(".status-pill") : null;
      if (cb.checked) {
        absentCount += 1;
        if (row) {
          row.classList.remove("is-present");
          row.classList.add("is-absent");
        }
        if (badge) {
          badge.className = "status-pill ct-badge-absent";
          badge.textContent = "ABSENT";
        }
      } else {
        if (row) {
          row.classList.remove("is-absent");
          row.classList.add("is-present");
        }
        if (badge) {
          badge.className = "status-pill ct-badge-present";
          badge.textContent = "PRESENT";
        }
      }
    });

    const presentCount = totalCount - absentCount;
    const pct = totalCount > 0 ? ((presentCount / totalCount) * 100).toFixed(2) : "0.00";

    if (totalEl) totalEl.textContent = String(totalCount);
    if (presentEl) presentEl.textContent = String(presentCount);
    if (absentEl) absentEl.textContent = String(absentCount);
    if (pctEl) pctEl.textContent = `${pct}%`;

    if (bulkPreviewTotal) bulkPreviewTotal.textContent = String(totalCount);
    if (bulkPreviewPresent) bulkPreviewPresent.textContent = String(presentCount);
    if (bulkPreviewAbsent) bulkPreviewAbsent.textContent = String(absentCount);
  }

  if (bulkInput) {
    bulkInput.addEventListener("input", () => {
      if (bulkDirtyBadge) {
        bulkDirtyBadge.classList.toggle("d-none", bulkInput.value.trim() === "");
      }
    });
  }

  if (applyBulkBtn && bulkInput) {
    applyBulkBtn.addEventListener("click", async () => {
      const csrfInput = form.querySelector("input[name='csrf_token']");
      const dateInput = form.querySelector("input[name='attendance_date']");
      const parseUrl = bulkInput.dataset.parseUrl;
      const mode = getSelectedBulkMode();

      applyBulkBtn.disabled = true;
      try {
        const response = await fetch(parseUrl, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfInput ? csrfInput.value : "",
          },
          body: JSON.stringify({
            text: bulkInput.value,
            mode: mode,
            date: dateInput ? dateInput.value : "",
          }),
        });

        if (!response.ok) {
          throw new Error(`Parser returned HTTP ${response.status}`);
        }
        const data = await response.json();

        // Sync UI mode if text included Date/Mode headers
        setSelectedBulkMode(data.mode);

        if (bulkDateNotice && bulkDateNoticeText && bulkDateSwitchLink) {
          if (data.parsed_date && dateInput && data.parsed_date !== dateInput.value) {
            bulkDateNoticeText.textContent = `Pasted text specifies Date: ${data.parsed_date}, while the page is currently on ${dateInput.value}.`;
            bulkDateSwitchLink.href = `${datePicker.dataset.baseUrl}?date=${encodeURIComponent(
              data.parsed_date
            )}`;
            bulkDateNotice.classList.remove("d-none");
            bulkDateNotice.classList.add("d-flex");
          } else {
            bulkDateNotice.classList.add("d-none");
            bulkDateNotice.classList.remove("d-flex");
          }
        }

        const absentSet = new Set((data.absent_ids || []).map((id) => String(id)));
        checkboxes.forEach((cb) => {
          cb.checked = absentSet.has(String(cb.value));
        });

        refreshStatsAndRowStyles();

        const invalidTokens = data.invalid_tokens || [];
        const duplicateTokens = data.duplicate_tokens || [];

        if (bulkInvalidAlert && bulkInvalidAlertText) {
          if (invalidTokens.length > 0) {
            bulkInvalidAlertText.textContent = `Rejected invalid / unrecognized roll number(s): ${invalidTokens.join(", ")}. Please correct the list before saving.`;
            bulkInvalidAlert.classList.remove("d-none");
          } else {
            bulkInvalidAlert.classList.add("d-none");
          }
        }

        renderBadgeList(
          bulkPreviewUnrecognized,
          invalidTokens,
          "None",
          "small text-success fw-medium mb-2",
          "badge bg-danger-subtle text-danger border border-danger-subtle"
        );
        renderBadgeList(
          bulkPreviewDuplicates,
          duplicateTokens,
          "None",
          "small text-muted mb-2",
          "badge bg-warning-subtle text-dark border border-warning-subtle"
        );

        lastPreviewRows = data.preview_rows || [];
        renderFullPreviewTable();

        if (bulkDirtyBadge) bulkDirtyBadge.classList.add("d-none");
        if (bulkApplyStatus) {
          bulkApplyStatus.textContent =
            data.mode === "PRESENT"
              ? `PRESENT Mode applied: ${data.present_count} Present, ${data.absent_count} Absent (${data.percentage.toFixed(2)}%).`
              : `ABSENT Mode applied: ${data.absent_count} Absent, ${data.present_count} Present (${data.percentage.toFixed(2)}%).`;
        }
      } catch (err) {
        if (bulkInvalidAlert && bulkInvalidAlertText) {
          bulkInvalidAlertText.textContent = `Could not parse roll list: ${err.message}`;
          bulkInvalidAlert.classList.remove("d-none");
        }
      } finally {
        applyBulkBtn.disabled = false;
      }
    });
  }

  if (clearBulkBtn && bulkInput) {
    clearBulkBtn.addEventListener("click", () => {
      bulkInput.value = "";
      if (bulkDirtyBadge) bulkDirtyBadge.classList.add("d-none");
      if (bulkInvalidAlert) bulkInvalidAlert.classList.add("d-none");
      if (bulkDateNotice) bulkDateNotice.classList.add("d-none");
      renderBadgeList(
        bulkPreviewUnrecognized,
        [],
        "None",
        "small text-success fw-medium mb-2",
        ""
      );
      renderBadgeList(bulkPreviewDuplicates, [], "None", "small text-muted mb-2", "");
      if (bulkApplyStatus) bulkApplyStatus.textContent = "";
      lastPreviewRows = [];
      renderFullPreviewTable();
    });
  }

  // Allow clicking anywhere on a row (except inputs/labels) to toggle ABSENT
  rows.forEach((row) => {
    const cb = row.querySelector(".absent-checkbox");
    if (!cb) return;
    cb.addEventListener("change", refreshStatsAndRowStyles);
    row.addEventListener("click", (e) => {
      if (
        e.target.closest("label") ||
        e.target.tagName === "INPUT" ||
        e.target.tagName === "A"
      ) {
        return;
      }
      cb.checked = !cb.checked;
      refreshStatsAndRowStyles();
    });
  });

  // Live search filter (preserves checked state of hidden rows)
  if (searchInput) {
    searchInput.addEventListener("input", () => {
      const q = searchInput.value.trim().toLowerCase();
      rows.forEach((row) => {
        const text = (row.dataset.search || "").toLowerCase();
        row.style.display = !q || text.includes(q) ? "" : "none";
      });
    });
  }

  // Clear all selected absentees
  if (clearBtn) {
    clearBtn.addEventListener("click", () => {
      checkboxes.forEach((cb) => {
        cb.checked = false;
      });
      if (bulkInvalidAlert) bulkInvalidAlert.classList.add("d-none");
      renderBadgeList(
        bulkPreviewUnrecognized,
        [],
        "None",
        "small text-success fw-medium mb-2",
        ""
      );
      renderBadgeList(bulkPreviewDuplicates, [], "None", "small text-muted mb-2", "");
      if (bulkApplyStatus) bulkApplyStatus.textContent = "";
      lastPreviewRows = [];
      renderFullPreviewTable();
      refreshStatsAndRowStyles();
    });
  }

  // Reload page when date picker changes
  if (datePicker) {
    datePicker.addEventListener("change", () => {
      if (datePicker.value) {
        window.location.href = `${datePicker.dataset.baseUrl}?date=${encodeURIComponent(
          datePicker.value
        )}`;
      }
    });
  }

  // Populate confirmation modal before saving
  if (openConfirmBtn && confirmModalEl && typeof bootstrap !== "undefined") {
    const bsModal = new bootstrap.Modal(confirmModalEl);
    const modalPresent = document.getElementById("modalPresentCount");
    const modalAbsent = document.getElementById("modalAbsentCount");
    const modalPct = document.getElementById("modalPctValue");
    const modalAbsentList = document.getElementById("modalAbsentList");

    openConfirmBtn.addEventListener("click", () => {
      const selected = checkboxes.filter((cb) => cb.checked);
      const absentCount = selected.length;
      const presentCount = totalCount - absentCount;
      const pct = totalCount > 0 ? ((presentCount / totalCount) * 100).toFixed(2) : "0.00";

      if (modalPresent) modalPresent.textContent = String(presentCount);
      if (modalAbsent) modalAbsent.textContent = String(absentCount);
      if (modalPct) modalPct.textContent = `${pct}%`;

      if (modalAbsentList) {
        modalAbsentList.innerHTML = "";
        if (absentCount === 0) {
          modalAbsentList.innerHTML =
            '<div class="text-success small fw-semibold">No absentees selected — all active students will be marked PRESENT (100%).</div>';
        } else {
          const ul = document.createElement("ul");
          ul.className = "list-group list-group-flush small";
          selected.forEach((cb) => {
            const li = document.createElement("li");
            li.className = "list-group-item px-0 py-1 d-flex justify-content-between";
            li.innerHTML = `<span class="fw-semibold text-danger">${cb.dataset.roll}</span><span>${cb.dataset.name}</span>`;
            ul.appendChild(li);
          });
          modalAbsentList.appendChild(ul);
        }
      }

      bsModal.show();
    });

    if (finalSubmitBtn) {
      finalSubmitBtn.addEventListener("click", () => {
        finalSubmitBtn.disabled = true;
        finalSubmitBtn.innerHTML =
          '<span class="spinner-border spinner-border-sm me-1"></span> Saving...';
        form.submit();
      });
    }
  }

  refreshStatsAndRowStyles();
}

function initChunksModal() {

  const chunksModal = document.getElementById("chunksModal");
  if (!chunksModal) return;  

  chunksModal.addEventListener("show.bs.modal", function (event) {

    const button = event.relatedTarget;
    const consultaId = button?.getAttribute("data-consulta-id");

    const tpl = document.getElementById(`chunks-content-${consultaId}`);
    const body = document.getElementById("chunks-modal-body");

    if (!tpl || !body) return;

    body.innerHTML = tpl.innerHTML;
  });

  chunksModal.addEventListener("hidden.bs.modal", function () {

    const body = document.getElementById("chunks-modal-body");
    if (body) body.innerHTML = "";

  });

}

function initDeleteModal(modalId = "deleteConfirmModal") {

  const deleteModal = document.getElementById("deleteConfirmModal")
  const deleteName = document.getElementById("deleteItemName")
  const confirmBtn = document.getElementById("confirmDeleteBtn")
  if (!deleteModal || !deleteName || !confirmBtn) return

  deleteModal.addEventListener("show.bs.modal", (event) => {
    const trigger = event.relatedTarget
    deleteName.textContent = trigger?.dataset.itemName || ""
    confirmBtn.setAttribute("form", trigger?.dataset.formId || "")
    confirmBtn.name = trigger?.dataset.submitName || ""
    confirmBtn.value = trigger?.dataset.submitValue || ""
    confirmBtn.disabled = !confirmBtn.form
  })

  confirmBtn.addEventListener("click", () => {
    window.bootstrap?.Modal.getInstance(deleteModal)?.hide()
  })
}

function initAdminUserSelection() {
  const selectAll = document.getElementById("select-all-users")
  const checkboxes = document.querySelectorAll(".user-row-checkbox")
  const bulkButtons = document.querySelectorAll(".admin-users-bulk-button")
  if (!selectAll) return
  selectAll.disabled = !checkboxes.length

  function updateBulkState() {
    const checkedCount = document.querySelectorAll(".user-row-checkbox:checked").length
    selectAll.checked = checkedCount > 0 && checkedCount === checkboxes.length
    selectAll.indeterminate = checkedCount > 0 && checkedCount < checkboxes.length
    bulkButtons.forEach((button) => {
      button.disabled = checkedCount === 0 || button.hasAttribute("data-process-busy")
    })
  }

  selectAll.addEventListener("change", function () {
    checkboxes.forEach((checkbox) => {
      checkbox.checked = selectAll.checked
    })
    updateBulkState()
  })

  checkboxes.forEach((checkbox) => {
    checkbox.addEventListener("change", updateBulkState)
  })

  updateBulkState()
}

function initBootstrapTooltips() {
  if (!window.bootstrap?.Tooltip) return

  document.querySelectorAll('[data-bs-toggle="tooltip"], [data-bs-tooltip="tooltip"]').forEach((element) => {
    window.bootstrap.Tooltip.getOrCreateInstance(element)
  })
}

initChunksModal();
initDeleteModal();
initAdminUserSelection();
initBootstrapTooltips();

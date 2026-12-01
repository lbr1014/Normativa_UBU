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
  const deleteQuestion = deleteModal?.querySelector(".delete-modal-question")

  if (!deleteModal || !deleteName || !confirmBtn) return

  let currentFormId = null
  let submitName = null
  let submitValue = null

  deleteModal.addEventListener("show.bs.modal", function (event) {

      const button = event.relatedTarget

      const itemName = button.getAttribute("data-item-name")
      const formId = button.getAttribute("data-form-id")
      submitName = button.getAttribute("data-submit-name")
      submitValue = button.getAttribute("data-submit-value")

      deleteName.textContent = itemName
      if (deleteQuestion) {
          const template = deleteQuestion.dataset.deleteTemplate || "{item}"
          deleteQuestion.firstChild.textContent = template.replace("__ITEM__", "").trim().replace(/\s+\?$/, " ")
      }
      currentFormId = formId

  })

  confirmBtn.addEventListener("click", function () {
      if (currentFormId) {
          const form = document.getElementById(currentFormId)
          if (form && submitName && submitValue) {
              const input = document.createElement("input")
              input.type = "hidden"
              input.name = submitName
              input.value = submitValue
              form.appendChild(input)
          }
          form?.submit()
      }
  })
}

function initAdminUserSelection() {
  const selectAll = document.getElementById("select-all-users")
  const checkboxes = document.querySelectorAll(".user-row-checkbox")
  const bulkButtons = document.querySelectorAll(".admin-users-bulk-button")
  if (!selectAll || !checkboxes.length) return

  function updateBulkState() {
    const checkedCount = document.querySelectorAll(".user-row-checkbox:checked").length
    selectAll.checked = checkedCount === checkboxes.length
    selectAll.indeterminate = checkedCount > 0 && checkedCount < checkboxes.length
    bulkButtons.forEach((button) => {
      button.disabled = checkedCount === 0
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

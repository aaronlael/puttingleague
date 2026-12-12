document.addEventListener('DOMContentLoaded', function () {
  var taken = document.getElementById('taken');
  var dose = document.getElementById('dose_mg');
  if (!taken || !dose) return;

  function updateDoseField() {
    dose.disabled = !taken.checked;
    dose.required = taken.checked;
    if (!taken.checked) dose.value = '';
  }

  taken.addEventListener('change', updateDoseField);
  updateDoseField();
});

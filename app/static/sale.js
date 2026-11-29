// New-sale form: add or remove product lines and keep the running total up to date.
(() => {
  const form = document.getElementById("sale-form");
  if (!form) return;
  const lines = document.getElementById("lines");
  const totalOut = document.getElementById("sale-total");
  const som = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, " ") + " so‘m";

  function recalc() {
    let total = 0;
    for (const line of lines.querySelectorAll(".sale-line")) {
      const option = line.querySelector("select").selectedOptions[0];
      const price = Number(option?.dataset.price || 0);
      const qty = Math.max(0, parseInt(line.querySelector("input").value, 10) || 0);
      const lineTotal = price * qty;
      total += lineTotal;
      line.querySelector(".line-total").textContent = lineTotal ? som(lineTotal) : "";
    }
    totalOut.textContent = som(total);
    const single = lines.children.length === 1;
    for (const button of lines.querySelectorAll(".remove-line")) button.hidden = single;
  }

  document.getElementById("add-line").addEventListener("click", () => {
    const line = lines.firstElementChild.cloneNode(true);
    line.querySelector("select").value = "";
    line.querySelector("input").value = "1";
    lines.appendChild(line);
    recalc();
    line.querySelector("select").focus();
  });

  lines.addEventListener("click", (event) => {
    const button = event.target.closest(".remove-line");
    if (!button || lines.children.length === 1) return;
    button.closest(".sale-line").remove();
    recalc();
  });

  form.addEventListener("input", recalc);
  recalc();
})();

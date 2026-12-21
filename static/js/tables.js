// Reuse translated column headers on narrow screens. Without JS the table scrolls.
document.querySelectorAll("[data-responsive-table] table").forEach((table) => {
  const headers = table.tHead?.rows[0]?.cells;
  if (!headers) return;

  const labels = Array.from(headers, (th) => th.textContent.trim());
  table.querySelectorAll("tbody > tr").forEach((row) => {
    if (row.cells.length !== labels.length) return;
    Array.from(row.cells).forEach((cell, index) => {
      cell.dataset.label = labels[index];
    });
  });
  table.classList.add("fd-stacked");
});

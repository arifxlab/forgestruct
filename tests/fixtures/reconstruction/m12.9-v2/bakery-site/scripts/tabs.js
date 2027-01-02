const tabs = document.querySelectorAll("[role=tab]");
tabs.forEach((tab) => {
  tab.onclick = () => {
    tabs.forEach((other) => {
      other.setAttribute("aria-selected", String(other === tab));
      document.getElementById(other.dataset.panel).hidden = other !== tab;
    });
  };
});

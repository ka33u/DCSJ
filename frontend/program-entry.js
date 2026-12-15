'use strict';
(() => {
  // Fragments from the original workbench are only available in the browser.
  const mainViews = new Set([
    'workbench', 'catalog', 'projects', 'materials', 'calibration', 'comparisons',
    'modeling', 'optimization', 'resources', 'about',
  ]);
  function openBookmarkedView() {
    if (mainViews.has(location.hash.slice(1))) {
      location.replace('/main' + location.search + location.hash);
    }
  }
  openBookmarkedView();
  window.addEventListener('hashchange', openBookmarkedView);
})();

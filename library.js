(() => {
  const rail = document.querySelector('.console-rail');
  const selectThumb = elasticTabs(rail);
  const tabs = [...rail.querySelectorAll('[data-tab]')];
  let active;
  function showTab(key, push = false) {
    if (key === active) return;
    const previous = active;
    active = key;
    if (push) history.pushState(null, '', `#${key}`);
    for (const tab of tabs) {
      const visible = tab.dataset.tab === key;
      document.getElementById(tab.dataset.tab).hidden = !visible;
      tab.tabIndex = visible ? 0 : -1;
    }
    selectThumb(key);
    window.scrollTo(0, 0);
    if (previous && key === 'local-library') refresh();
  }
  const syncTab = () => showTab(location.hash === '#local-library' ? 'local-library' : 'setup');
  for (const tab of tabs) tab.addEventListener('click', () => showTab(tab.dataset.tab, true));
  rail.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const key = event.key === 'Home' ? 'setup' : event.key === 'End' ? 'local-library' : active === 'setup' ? 'local-library' : 'setup';
    showTab(key, true);
    tabs.find(tab => tab.dataset.tab === key).focus();
  });
  window.addEventListener('hashchange', syncTab);
  syncTab();
  const byId = id => document.getElementById(`library-${id}`);
  const status = byId('status');
  const list = byId('list');
  let assignments = [];
  let loadedList = false;
  let offset = 0;

  function append(parent, tag, text) {
    const element = document.createElement(tag);
    element.textContent = text;
    parent.append(element);
    return element;
  }

  async function request(path) {
    const response = await fetch(`/library/${path}`, { cache: 'no-store' });
    if (!response.ok) throw new Error('读取题库失败，请重试。');
    return response.json();
  }

  function question(parent, item, number) {
    const article = append(parent, 'article', '');
    append(article, 'h4', `${number}. ${item.title}`);
    const options = append(article, 'ul', '');
    for (const [letter, text] of item.options || []) {
      const option = append(options, 'li', `${letter}. ${text}`);
      if (item.correctOptionTexts?.includes(text)) option.style.fontWeight = '700';
    }
    append(article, 'p', `${item.answerSource === 'platform' ? '平台正确答案' : '历史答案'}：${item.answer}`);
    if (item.correctOptionTexts?.length) append(article, 'p', item.correctOptionTexts.join(' / '));
    if (item.needsReview) append(article, 'p', '请选择原作业核对答案和选项。');
  }

  function render() {
    const terms = byId('search').value.trim().toLocaleLowerCase().split(/\s+/);
    const groups = new Map();
    for (const assignment of assignments) {
      const text = `${assignment.course} ${assignment.title} ${assignment.ordinal}`.toLocaleLowerCase();
      if (!terms.every(term => text.includes(term))) continue;
      if (!groups.has(assignment.course)) groups.set(assignment.course, []);
      groups.get(assignment.course).push(assignment);
    }
    list.replaceChildren();
    status.textContent = groups.size ? `已存档 ${assignments.length} 份作业` : (assignments.length ? '没有匹配的作业。' : '打开已批阅作业，从题库助手抓取并保存。');
    for (const [course, entries] of groups) {
      append(list, 'h3', course);
      for (const entry of entries) {
        const details = append(list, 'details', '');
        append(details, 'summary', `${entry.title}${entry.ordinal ? ` · 第 ${entry.ordinal} 次` : ''} · ${entry.count} 道`);
        append(details, 'p', `抓取时间 ${new Date(entry.capturedAt).toLocaleString()}`);
        const download = append(details, 'a', '导出本次 JSON');
        download.className = 'btn ghost';
        download.href = `/library/assignments/${entry.id}/export`;
        const body = append(details, 'div', '');
        let loaded = false;
        let loading = false;
        details.addEventListener('toggle', async () => {
          if (!details.open || loaded || loading) return;
          loading = true;
          body.textContent = '读取题目…';
          try {
            const record = await request(`assignments/${entry.id}`);
            body.replaceChildren();
            if (record.captureDiagnostics?.dropped) {
              append(body, 'p', `有 ${record.captureDiagnostics.dropped} 处未解析，请对照原作业补题。`);
            }
            record.items.forEach((item, index) => question(body, item, index + 1));
            loaded = true;
          } catch (error) {
            body.textContent = `${error.message} 收起后可重新打开。`;
          } finally {
            loading = false;
          }
        });
      }
    }
  }

  byId('search').addEventListener('input', render);
  byId('history-more').addEventListener('click', async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const items = await request(`history?offset=${offset}`);
      items.forEach((item, index) => question(byId('history'), item, offset + index + 1));
      offset += items.length;
      button.textContent = items.length === 50 ? '加载更多' : (offset ? '已全部显示' : '暂无历史题目');
      button.disabled = items.length !== 50;
    } catch (error) {
      button.textContent = error.message;
      button.disabled = false;
    }
  });
  async function refresh() {
    try {
      const items = await request('assignments');
      if (loadedList && JSON.stringify(items) === JSON.stringify(assignments)) return;
      assignments = items;
      loadedList = true;
      render();
    } catch (error) {
      status.textContent = error.message;
    }
  }
  window.addEventListener('focus', refresh);
  refresh();
})();

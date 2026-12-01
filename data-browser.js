(() => {
  const labels = {
    title: 'Título',
    name: 'Aparelho',
    price: 'Preço',
    author: 'Autor',
    original_year: 'Ano original',
    read_year: 'Ano de leitura',
    publication_year: 'Ano de publicação',
    pages: 'Páginas',
    genre: 'Gênero',
    beat_date: 'Data de conclusão',
    year_played: 'Ano da jogatina',
    platform: 'Plataforma',
    score: 'Nota',
    review: 'Review',
    reason: 'Motivo',
    ign_rank: 'Posição na IGN',
    year_added: 'Ano de inclusão',
    priority: 'Prioridade',
    estimated_chance: 'Chance estimada',
    where_to_watch: 'Onde assistir',
    year: 'Ano de lançamento',
    watched_year: 'Ano em que assisti',
    watcheddate: 'Data em que assisti',
    director: 'Direção',
    directors: 'Direção',
    distributor: 'Distribuição',
    ano: 'Ano',
    data: 'Data',
    idade: 'Idade',
    categoria: 'Categoria',
    subcategoria: 'Subcategoria',
    descricao: 'Descrição',
    tipo_data: 'Tipo de registro',
    fonte: 'Fonte',
    fonte_data: 'Fonte da data',
    verificado_em: 'Verificado em',
  };

  const dataset = document.getElementById('data-dataset');
  const query = document.getElementById('data-query');
  const queryField = document.getElementById('data-query-field');
  const pageSize = document.getElementById('data-page-size');
  const pageSizeField = document.getElementById('data-page-size-field');
  const download = document.getElementById('data-download');
  const status = document.getElementById('data-status');
  const scroll = document.getElementById('data-scroll');
  const table = document.getElementById('data-table');
  const documentView = document.getElementById('data-document');
  const pages = document.getElementById('data-pages');
  const pageNumber = document.getElementById('data-page-number');
  const previous = document.getElementById('data-prev');
  const next = document.getElementById('data-next');

  let currentData;
  let currentPage = 1;
  let loadVersion = 0;

  const normalize = value => String(value ?? '')
    .normalize('NFD')
    .replace(/\p{Diacritic}/gu, '')
    .toLocaleLowerCase('pt-BR');
  const number = value => value.toLocaleString('pt-BR');

  function renderHeader(fields) {
    const row = document.createElement('tr');
    for (const field of fields) {
      const header = document.createElement('th');
      header.scope = 'col';
      header.textContent = labels[field.toLowerCase()] ?? field;
      row.append(header);
    }
    table.tHead.replaceChildren(row);
  }

  function renderRow(record, fields) {
    const row = document.createElement('tr');
    for (const field of fields) {
      const cell = row.insertCell();
      const value = record[field]?.trim();

      if (['review', 'reason', 'descricao'].includes(field)) cell.className = 'data-long';
      if (['fonte', 'fonte_data'].includes(field)) cell.className = 'data-source';

      if (/^https?:\/\/[^\s]+$/i.test(value ?? '')) {
        const link = document.createElement('a');
        link.href = value;
        link.textContent = value;
        cell.append(link);
      } else {
        cell.textContent = value || '—';
      }
    }
    return row;
  }

  function renderResults() {
    if (!currentData) return;
    const { fields, rows } = currentData;
    const terms = normalize(query.value).trim().split(/\s+/).filter(Boolean);
    const matches = rows.filter(({ text }) => terms.every(term => text.includes(term)));
    const limit = pageSize.value === 'all' ? Math.max(matches.length, 1) : Number(pageSize.value);
    const pageCount = Math.max(1, Math.ceil(matches.length / limit));
    currentPage = Math.min(currentPage, pageCount);
    const start = (currentPage - 1) * limit;
    const end = Math.min(start + limit, matches.length);
    const visible = matches.slice(start, end);

    table.tBodies[0].replaceChildren(...visible.map(({ record }) => renderRow(record, fields)));
    scroll.hidden = !matches.length;
    pages.hidden = pageCount === 1;
    previous.disabled = currentPage === 1;
    next.disabled = currentPage === pageCount;
    pageNumber.textContent = `Página ${currentPage} de ${pageCount}`;
    status.textContent = matches.length
      ? `Mostrando ${number(start + 1)}–${number(end)} de ${number(matches.length)} ${terms.length ? 'resultados' : 'registros'}.`
      : 'Nenhum registro encontrado.';
  }

  async function loadDataset() {
    const version = ++loadVersion;
    const option = dataset.selectedOptions[0];
    const path = option.value;
    const isDocument = option.dataset.format === 'text';

    currentData = undefined;
    currentPage = 1;
    query.value = '';
    query.disabled = pageSize.disabled = true;
    queryField.hidden = pageSizeField.hidden = isDocument;
    scroll.hidden = pages.hidden = documentView.hidden = true;
    scroll.scrollLeft = 0;
    download.href = path;
    download.textContent = isDocument ? 'Baixar texto' : 'Baixar CSV';
    status.textContent = 'Carregando registros…';

    try {
      const data = isDocument ? await readTextFile(path) : await readCsv(path);
      if (version !== loadVersion) return;

      if (isDocument) {
        documentView.textContent = data;
        documentView.hidden = false;
        status.textContent = option.textContent;
        return;
      }

      const fields = data.meta.fields ?? [];
      const rows = data.data.map(record => ({
        record,
        text: normalize(fields.map(field => record[field]).join(' ')),
      }));
      currentData = { fields, rows };
      scroll.setAttribute('aria-label', `Tabela de ${option.textContent.toLowerCase()}`);
      table.setAttribute('aria-label', option.textContent);
      renderHeader(fields);
      query.disabled = pageSize.disabled = false;
      renderResults();
    } catch {
      if (version === loadVersion) {
        status.textContent = 'Não foi possível carregar este arquivo. Recarregue a página para tentar novamente.';
      }
    }
  }

  function goToPage(step) {
    currentPage += step;
    renderResults();
    scroll.focus({ preventScroll: true });
    scroll.scrollIntoView({ block: 'start' });
  }

  function resetPage() {
    currentPage = 1;
    renderResults();
  }

  dataset.addEventListener('change', loadDataset);
  query.addEventListener('input', resetPage);
  pageSize.addEventListener('change', resetPage);
  previous.addEventListener('click', () => goToPage(-1));
  next.addEventListener('click', () => goToPage(1));
  loadDataset();
})();

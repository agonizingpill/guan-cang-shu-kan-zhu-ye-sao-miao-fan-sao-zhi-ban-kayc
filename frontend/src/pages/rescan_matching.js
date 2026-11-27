import {request} from '../api.js';
import {el, display} from '../dom.js';
import {status, titleBlock} from '../widgets.js';

export const title = '新图概率配对交割';
export const key = 'rescan_matching';

const STATUS_TEXT = {locked: '人工锁定', auto: '唯一最优', review: '并列待复核', manual: '无候选待人工'};

function pairTable(workbook, canWrite) {
  const rows = workbook.suggestion.pairs || [];
  const headers = [
    el('th', {scope: 'col'}, '待返扫页'),
    el('th', {scope: 'col'}, '图号'),
    el('th', {scope: 'col'}, '识别概率'),
    el('th', {scope: 'col'}, '配对来源'),
  ];
  if (canWrite) headers.push(el('th', {scope: 'col'}, '人工锁定'));
  return el('div', {class: 'scroll'},
    el('table', {},
      el('thead', {}, el('tr', {}, ...headers)),
      el('tbody', {}, rows.map(row => {
        const select = el('select', {name: 'asset', disabled: canWrite ? undefined : ''},
          el('option', {value: '', selected: row.asset ? undefined : ''}, '（待选图号）'),
          ...(workbook.suggestion.candidate_assets || []).map(asset =>
            el('option', {value: asset, selected: asset === row.asset ? '' : undefined}, asset)));
        const cells = [
          el('td', {}, String(row.page)),
          el('td', {}, select),
          el('td', {}, row.probability == null ? '—' : row.probability.toFixed(4)),
          el('td', {}, STATUS_TEXT[row.status] || row.status),
        ];
        if (canWrite) {
          const lock = el('button', {type: 'button', class: 'quiet'}, '锁定此配对');
          lock.addEventListener('click', async () => {
            if (!select.value) { notice('请先选择图号', 'error'); return; }
            try {
              await request('/asset_suggestions/lock-match',
                {code: workbook.code, page: row.page, asset: select.value});
              await refresh();
            } catch (error) { notice(error.message, 'error'); }
          });
          cells.push(el('td', {}, lock));
        }
        return el('tr', {}, ...cells);
      }))));
}

let refresh = () => {};
function notice(message, kind = '') {
  document.querySelectorAll('.matching-notice').forEach(box =>
    box.replaceChildren(status(message, kind)));
}

function workbookCard(workbook, role, batches) {
  const batch = batches.find(b => b.code === workbook.batch);
  const candidateAssets = batch ? batch.assets : [];
  const enriched = {...workbook, suggestion: {...workbook.suggestion, candidate_assets: candidateAssets}};
  const canWrite = role === 'reviewer' || role === 'operator';
  const rematch = el('button', {type: 'button'}, '剔除占用图并重配余页');
  rematch.addEventListener('click', async () => {
    try {
      await request('/asset_suggestions/rematch', {code: workbook.code});
      await refresh();
    } catch (error) { notice(error.message, 'error'); }
  });
  const stateBadge = el('span', {class: 'badge ' + workbook.state}, workbook.state);
  return el('article', {class: 'record workbook'},
    el('h3', {}, '工作簿 ' + workbook.code, ' ', stateBadge),
    el('dl', {},
      el('dt', {}, '值班单'), el('dd', {}, workbook.slot),
      el('dt', {}, '图档批次'), el('dd', {}, workbook.batch + '（第 ' + workbook.version + ' 版）'),
      el('dt', {}, '联合概率'), el('dd', {}, display(workbook.joint_probability)),
      el('dt', {}, '待处理页'), el('dd', {}, display(workbook.suggestion.pending_pages))),
    pairTable(enriched, canWrite),
    canWrite ? el('div', {class: 'row-actions'}, rematch) : null);
}

function batchForm(role) {
  const code = el('input', {name: 'code', required: '', value: 'BAT-101'});
  const slot = el('input', {name: 'slot', required: '', value: 'RS-101'});
  const candidates = el('textarea', {name: 'candidates', required: '', placeholder:
    '{"103":{"IMG-0001":0.82,"IMG-0002":0.11},"109":{"IMG-0001":0.07,"IMG-0002":0.91}}'});
  const assets = el('textarea', {name: 'assets', required: '', placeholder: '["IMG-0001","IMG-0002"]'});
  const form = el('form', {class: 'action'},
    el('h3', {}, '接收返扫机新图档'),
    el('p', {}, '图档只有图号与各候选页识别概率。提交后按联合概率给出一对一配对，并列页转复核。'),
    el('div', {class: 'fields'},
      el('label', {}, el('span', {}, '图档批次号'), code),
      el('label', {}, el('span', {}, '值班单号'), slot),
      el('label', {}, el('span', {}, '图号清单 JSON'), assets),
      el('label', {}, el('span', {}, '候选概率 JSON'), candidates)),
    el('button', {type: 'submit'}, '接收并生成配对建议'),
    el('div', {class: 'matching-notice'}));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    try {
      const payload = {
        code: code.value.trim(), slot: slot.value.trim(),
        assets: JSON.parse(assets.value), candidates: JSON.parse(candidates.value),
      };
      await request('/rescan_batches/receive-batch', payload);
      notice('已接收图档并生成工作簿', 'ok');
      await refresh();
    } catch (error) { notice(error.message, 'error'); }
  });
  return (role === 'operator' || role === 'reviewer') ? form : null;
}

export async function render(root, role) {
  const panel = el('section', {class: 'ledger', 'aria-label': title});
  refresh = async () => {
    try {
      const [workbooks, batches] = await Promise.all([
        request('/asset_suggestions'), request('/rescan_batches')]);
      const cards = workbooks.length
        ? el('div', {class: 'records grid'}, workbooks.map(w => workbookCard(w, role, batches)))
        : status('暂无配对工作簿。先接收一批返扫机新图。');
      panel.replaceChildren(el('h2', {}, '配对工作簿'), cards);
    } catch (error) {
      panel.replaceChildren(status(error.message, 'error'));
    }
  };
  const form = batchForm(role);
  root.replaceChildren(
    titleBlock('逐页返扫交割', title,
      '新图无页号，按联合概率求最高的一对一配对；并列交复核员锁定，余页自动重配。图档更新后旧建议作废，撞图归先签收的一单。'),
    el('div', {class: 'work split'}, panel,
      form ? el('section', {class: 'actions'}, form) : null));
  await refresh();
}

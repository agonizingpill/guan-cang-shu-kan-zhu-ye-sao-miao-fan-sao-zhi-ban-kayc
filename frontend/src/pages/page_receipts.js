        import {workspace} from '../workspace.js';
        import {el} from '../dom.js';

        const page = {
  "title": "逐页新图交割",
  "module": "逐页返扫交割",
  "caption": "逐页返扫交割",
  "detail": "凭配对工作簿签收：待返扫页全部配齐（无并列、无缺图）才签发凭证。撞图的工作簿会被退回，剔除占用图重配后再提交。",
  "path": "/page_receipts",
  "columns": [
    {
      "name": "code",
      "label": "编号"
    },
    {
      "name": "slot",
      "label": "已预约值班单"
    },
    {
      "name": "suggestion",
      "label": "配对工作簿"
    },
    {
      "name": "mapped_pages",
      "label": "原页号与新图编号"
    },
    {
      "name": "checked_by",
      "label": "复核员"
    },
    {
      "name": "receipt_hash",
      "label": "逐页凭证 SHA-256"
    }
  ],
  "layout": "stack",
  "view": "table",
  "actions": [
    {
      "name": "accept_pages",
      "label": "复核员签收交割凭证",
      "path": "/page_receipts/accept-pages",
      "fields": [
        {
          "name": "code",
          "label": "交割号",
          "kind": "text",
          "initial": "RC-101"
        },
        {
          "name": "slot",
          "label": "预约号",
          "kind": "text",
          "initial": "RS-101"
        },
        {
          "name": "suggestion",
          "label": "配对工作簿号",
          "kind": "text",
          "initial": "WB-RS-101-V1"
        },
        {
          "name": "mapped_pages",
          "label": "页码和新图号",
          "kind": "json",
          "initial": [
            {
              "page": 103,
              "asset": "IMG-0001"
            },
            {
              "page": 109,
              "asset": "IMG-0002"
            },
            {
              "page": 116,
              "asset": "IMG-0003"
            }
          ]
        }
      ],
      "help": "工作簿须为可签收状态且基于最新图档；每页配对须落在工作簿建议或人工锁定内。",
      "roles": [
        "reviewer"
      ],
      "success": "已写入"
    }
  ]
};

        export const {title} = page;
        export const key = "page_receipts";
        export async function render(root, role) {
          await workspace(root, role, page);

        }

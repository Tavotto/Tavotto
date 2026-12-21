{
 "layout": "main",
 "canvas_id": "page1",
 "base_revision": "r-3a9f",
 "digest": {
  "page": {
   "w_mm": 180,
   "h_mm": 60,
   "margin_mm": 5,
   "column_mm": [
    88,
    180
   ],
   "gap_mm": 3
  },
  "figures": [
   {
    "ref": "P1",
    "file": "growth.py",
    "box_mm": [
     5,
     5,
     40,
     50
    ],
    "size_mm": [
     40,
     50
    ],
    "in_scope": true,
    "label": "(a)",
    "kind": "line",
    "series": [
     "control",
     "treated"
    ],
    "axes": [
     {
      "x": "Time (h)",
      "y": "OD600"
     }
    ]
   },
   {
    "ref": "P2",
    "file": "dose.py",
    "box_mm": [
     48,
     5,
     40,
     50
    ],
    "size_mm": [
     40,
     50
    ],
    "in_scope": true,
    "label": "(b)",
    "kind": "line",
    "series": [
     "control",
     "treated"
    ],
    "axes": [
     {
      "x": "Dose (uM)",
      "y": "Response"
     }
    ]
   },
   {
    "ref": "P3",
    "file": "heatmap.py",
    "box_mm": [
     91,
     5,
     40,
     50
    ],
    "size_mm": [
     40,
     50
    ],
    "in_scope": true,
    "label": "(c)",
    "kind": "heatmap",
    "colorbar": true
   },
   {
    "ref": "P4",
    "file": "survival.py",
    "box_mm": [
     134,
     5,
     41,
     50
    ],
    "size_mm": [
     41,
     50
    ],
    "in_scope": true,
    "label": "(d)",
    "kind": "step",
    "series": [
     "control",
     "treated"
    ],
    "axes": [
     {
      "x": "Days",
      "y": "Survival"
     }
    ]
   }
  ]
 },
 "panels_by_ref": {
  "P1": "growth",
  "P2": "dose",
  "P3": "heatmap",
  "P4": "survival"
 },
 "unmeasured": [],
 "opened_sessions": []
}

-- Isolated case bootstrap, not a substitute for runtime financial processing.
-- Opening capital is published as an external FundingFact and processed by the real wallet.
BEGIN;
INSERT INTO tenant_info(id,name) VALUES('0192f7b2-5c00-7000-8000-000000000001','Marketpulse tenant')
ON CONFLICT(id) DO NOTHING;
INSERT INTO workflow_info(id,env,tenant_id,name,status,dag_config,properties,created_by,updated_by)
VALUES('0192f7b2-5c00-7000-8000-000000000002','e2e','0192f7b2-5c00-7000-8000-000000000001',
 'Marketpulse autonomy','RUNNING',
 '{
 "nodes": [
  {
   "id": 1,
   "name": "Twitter",
   "stage": "TWITTER@INPUT",
   "position": {
    "x": 0,
    "y": 0
   },
   "config": {
    "module": "datafeed"
   }
  },
  {
   "id": 2,
   "name": "TruthSocial",
   "stage": "TRUTHSOCIAL@INPUT",
   "position": {
    "x": 280,
    "y": 0
   },
   "config": {
    "module": "datafeed"
   }
  },
  {
   "id": 3,
   "name": "Binance",
   "stage": "BINANCE@INPUT",
   "position": {
    "x": 560,
    "y": 0
   },
   "config": {
    "module": "datafeed"
   }
  },
  {
   "id": 4,
   "name": "Evaluator",
   "stage": "MAS@EVALUATION",
   "position": {
    "x": 840,
    "y": 0
   },
   "config": {
    "module": "evaluator"
   }
  },
  {
   "id": 5,
   "name": "Strategy",
   "stage": "PYCODE@EVALUATION",
   "position": {
    "x": 0,
    "y": 170
   },
   "config": {
    "module": "strategy"
   }
  },
  {
   "id": 6,
   "name": "Order",
   "stage": "DEFAULT@TRANSACTION",
   "position": {
    "x": 280,
    "y": 170
   },
   "config": {
    "module": "order"
   }
  },
  {
   "id": 7,
   "name": "Backtest",
   "stage": "POST",
   "position": {
    "x": 560,
    "y": 170
   },
   "config": {
    "module": "backtest"
   }
  },
  {
   "id": 8,
   "name": "Wallet",
   "stage": "POST",
   "position": {
    "x": 840,
    "y": 170
   },
   "config": {
    "module": "wallet"
   }
  },
  {
   "id": 10,
   "name": "Logger",
   "stage": "POST",
   "position": {
    "x": 0,
    "y": 340
   },
   "config": {
    "module": "logger"
   }
  },
  {
   "id": 11,
   "name": "Notifier",
   "stage": "EMAIL@POST",
   "position": {
    "x": 280,
    "y": 340
   },
   "config": {
    "module": "notifier"
   }
  },
  {
   "id": 12,
   "name": "Exporter",
   "stage": "OUTPUT",
   "position": {
    "x": 560,
    "y": 340
   },
   "config": {
    "module": "exporter"
   }
  }
 ],
 "connections": [
  {
   "source": "1",
   "target": "4",
   "id": "edge-1"
  },
  {
   "source": "2",
   "target": "4",
   "id": "edge-2"
  },
  {
   "source": "3",
   "target": "4",
   "id": "edge-3"
  },
  {
   "source": "1",
   "target": "5",
   "id": "edge-4"
  },
  {
   "source": "2",
   "target": "5",
   "id": "edge-5"
  },
  {
   "source": "3",
   "target": "5",
   "id": "edge-6"
  },
  {
   "source": "4",
   "target": "5",
   "id": "edge-7"
  },
  {
   "source": "5",
   "target": "6",
   "id": "edge-8"
  },
  {
   "source": "5",
   "target": "11",
   "id": "edge-9"
  },
  {
   "source": "11",
   "target": "5",
   "id": "edge-10"
  },
  {
   "source": "5",
   "target": "12",
   "id": "edge-11"
  },
  {
   "source": "12",
   "target": "5",
   "id": "edge-12"
  },
  {
   "source": "5",
   "target": "10",
   "id": "edge-13"
  },
  {
   "source": "7",
   "target": "5",
   "id": "edge-14"
  },
  {
   "source": "6",
   "target": "5",
   "id": "edge-15"
  },
  {
   "source": "8",
   "target": "5",
   "id": "edge-16"
  }
 ]
}',
 '{"mode":"paper"}', 'marketpulse-e2e','marketpulse-e2e')
ON CONFLICT(id) DO NOTHING;
INSERT INTO ledger_info(id,tenant_id,account_id,exchange,mode,env)
VALUES('0192f7b2-5c00-7000-8000-000000000004','0192f7b2-5c00-7000-8000-000000000001',
 '0192f7b2-5c00-7000-8000-000000000003','BINANCE','paper','e2e')
ON CONFLICT(id) DO NOTHING;
INSERT INTO exporter_info(id,env,tenant_id,name,provider,transport,configuration)
VALUES('0192f7b2-5c00-7000-8000-000000000005','e2e','0192f7b2-5c00-7000-8000-000000000001',
 'Marketpulse Kafka','kafka','kafka','{}')
ON CONFLICT(id) DO NOTHING;
COMMIT;

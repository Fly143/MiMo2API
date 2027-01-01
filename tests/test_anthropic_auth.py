"""Regression tests for API-key authentication across all 9 /v1/messages* Anthropic routes."""
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.anthropic_routes as anthropic_routes
import app.routes as app_routes


class TestAnthropicRoutesAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = FastAPI()
        cls.app.include_router(anthropic_routes.router)
        cls.client = TestClient(cls.app)

    def _call_all_endpoints(self, headers=None):
        hdrs = headers or {}
        return [
            ("POST /v1/messages", self.client.post("/v1/messages", json={"model": "mimo-v2.5", "messages": []}, headers=hdrs)),
            ("POST /v1/messages/count_tokens", self.client.post("/v1/messages/count_tokens", json={"messages": [{"role": "user", "content": "hi"}]}, headers=hdrs)),
            ("GET /v1/messages/{id}", self.client.get("/v1/messages/msg_test_123", headers=hdrs)),
            ("POST /v1/messages/batches", self.client.post("/v1/messages/batches", json={"requests": []}, headers=hdrs)),
            ("GET /v1/messages/batches", self.client.get("/v1/messages/batches", headers=hdrs)),
            ("GET /v1/messages/batches/{id}", self.client.get("/v1/messages/batches/batch_test_123", headers=hdrs)),
            ("POST /v1/messages/batches/{id}/cancel", self.client.post("/v1/messages/batches/batch_test_123/cancel", headers=hdrs)),
            ("GET /v1/messages/batches/{id}/results", self.client.get("/v1/messages/batches/batch_test_123/results", headers=hdrs)),
            ("DELETE /v1/messages/batches/{id}", self.client.delete("/v1/messages/batches/batch_test_123", headers=hdrs)),
        ]

    def test_all_nine_anthropic_routes_reject_missing_and_invalid_api_keys(self):
        with patch.object(anthropic_routes, "validate_api_key", side_effect=lambda auth: auth == "Bearer sk-valid-key"), \
             patch.object(anthropic_routes, "_anthropic_create_batch") as mock_create_batch, \
             patch.object(anthropic_routes, "_anthropic_delete_batch") as mock_delete_batch, \
             patch.object(anthropic_routes, "_anthropic_list_batches") as mock_list_batches:
            for headers in (
                {},
                {"Authorization": "Bearer sk-wrong"},
                {"x-api-key": "sk-wrong"},
                {"Authorization": "   ", "x-api-key": "   "},
            ):
                for label, resp in self._call_all_endpoints(headers=headers):
                    self.assertEqual(resp.status_code, 401, f"{label} with {headers} returned {resp.status_code}: {resp.text}")
                    detail = resp.json().get("detail") or {}
                    self.assertEqual((detail.get("error") or {}).get("type"), "authentication_error", f"{label} body={resp.text}")

            mock_create_batch.assert_not_called()
            mock_delete_batch.assert_not_called()
            mock_list_batches.assert_not_called()

    def test_all_nine_anthropic_routes_accept_valid_bearer_and_x_api_key(self):
        with patch.object(anthropic_routes, "validate_api_key", side_effect=lambda auth: auth == "Bearer sk-valid-key"), \
             patch.object(anthropic_routes.config_manager, "get_next_account", return_value=None), \
             patch.object(anthropic_routes, "_anthropic_get_message", return_value={"id": "msg_1", "type": "message"}) as mock_get_msg, \
             patch.object(anthropic_routes, "_anthropic_create_batch", return_value={"id": "batch_new", "processing_status": "in_progress"}) as mock_create_batch, \
             patch.object(anthropic_routes, "_anthropic_process_batch_requests", new=AsyncMock(return_value=None)), \
             patch.object(anthropic_routes, "_anthropic_list_batches", return_value={"data": [], "has_more": False}) as mock_list_batches, \
             patch.object(anthropic_routes, "_anthropic_get_batch", return_value={"id": "batch_123", "processing_status": "ended"}), \
             patch.object(anthropic_routes, "_anthropic_cancel_batch", return_value={"id": "batch_123", "processing_status": "canceling"}), \
             patch.object(anthropic_routes, "_anthropic_get_batch_results", return_value=[{"custom_id": "1", "result": {"type": "succeeded"}}]), \
             patch.object(anthropic_routes, "_anthropic_delete_batch") as mock_delete_batch:
            header_sets = (
                {"Authorization": "Bearer sk-valid-key"},
                {"x-api-key": "sk-valid-key"},
                {"Authorization": "  ", "x-api-key": "sk-valid-key"},
            )
            for headers in header_sets:
                # 1. POST /v1/messages (reaches handler -> 503 no mimo account, proving auth passed)
                r_msg = self.client.post("/v1/messages", json={"model": "mimo-v2.5", "messages": []}, headers=headers)
                self.assertEqual(r_msg.status_code, 503, f"messages failed for {headers}: {r_msg.text}")

                # 2. POST /v1/messages/count_tokens
                r_tok = self.client.post("/v1/messages/count_tokens", json={"messages": [{"role": "user", "content": "hi"}]}, headers=headers)
                self.assertEqual(r_tok.status_code, 200, f"count_tokens failed for {headers}: {r_tok.text}")

                # 3. GET /v1/messages/{message_id}
                r_get = self.client.get("/v1/messages/msg_1", headers=headers)
                self.assertEqual(r_get.status_code, 200, f"get_message failed for {headers}: {r_get.text}")

                # 4. POST /v1/messages/batches
                r_cb = self.client.post("/v1/messages/batches", json={"model": "mimo-v2.5", "requests": []}, headers=headers)
                self.assertEqual(r_cb.status_code, 200, f"create_batch failed for {headers}: {r_cb.text}")
                self.assertEqual(r_cb.json()["id"], "batch_new")

                # 5. GET /v1/messages/batches (must NOT be shadowed by /v1/messages/{message_id})
                r_lb = self.client.get("/v1/messages/batches", headers=headers)
                self.assertEqual(r_lb.status_code, 200, f"list_batches failed for {headers}: {r_lb.text}")
                self.assertEqual(r_lb.json(), {"data": [], "has_more": False})

                # 6. GET /v1/messages/batches/{batch_id}
                r_gb = self.client.get("/v1/messages/batches/batch_123", headers=headers)
                self.assertEqual(r_gb.status_code, 200, f"get_batch failed for {headers}: {r_gb.text}")

                # 7. POST /v1/messages/batches/{batch_id}/cancel
                r_can = self.client.post("/v1/messages/batches/batch_123/cancel", headers=headers)
                self.assertEqual(r_can.status_code, 200, f"cancel_batch failed for {headers}: {r_can.text}")

                # 8. GET /v1/messages/batches/{batch_id}/results
                r_res = self.client.get("/v1/messages/batches/batch_123/results", headers=headers)
                self.assertEqual(r_res.status_code, 200, f"batch_results failed for {headers}: {r_res.text}")
                self.assertIn("succeeded", r_res.text)

                # 9. DELETE /v1/messages/batches/{batch_id}
                r_del = self.client.delete("/v1/messages/batches/batch_123", headers=headers)
                self.assertEqual(r_del.status_code, 200, f"delete_batch failed for {headers}: {r_del.text}")

            self.assertEqual(mock_list_batches.call_count, 3)
            self.assertEqual(mock_create_batch.call_count, 3)
            self.assertEqual(mock_delete_batch.call_count, 3)
            self.assertEqual(mock_get_msg.call_count, 3)

    def test_real_validate_api_key_integration(self):
        with patch.object(app_routes.config_manager.config, "api_keys", "sk-real-test-key"), \
             patch.object(anthropic_routes, "_anthropic_list_batches", return_value={"data": [], "has_more": False}):
            self.assertEqual(self.client.get("/v1/messages/batches").status_code, 401)
            self.assertEqual(self.client.get("/v1/messages/batches", headers={"Authorization": "Bearer sk-wrong"}).status_code, 401)
            self.assertEqual(self.client.get("/v1/messages/batches", headers={"Authorization": "Bearer sk-real-test-key"}).status_code, 200)
            self.assertEqual(self.client.get("/v1/messages/batches", headers={"x-api-key": "sk-real-test-key"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()

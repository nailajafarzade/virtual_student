import unittest
from unittest.mock import Mock, patch

from app.llm_runtime.ollama_client import generate


class OllamaOptionsTest(unittest.TestCase):
    def test_cpu_override_is_forwarded_without_changing_the_reply(self):
        response = Mock(status_code=200)
        response.json.return_value = {"response": "Five apples!"}
        with patch("app.config.settings.ollama_num_gpu", 0), patch(
            "app.llm_runtime.ollama_client.requests.post", return_value=response
        ) as post:
            self.assertEqual(generate("How many?"), "Five apples!")
        self.assertEqual(post.call_args.kwargs["json"]["options"]["num_gpu"], 0)

    def test_unset_override_keeps_automatic_device_selection(self):
        response = Mock(status_code=200)
        response.json.return_value = {"response": "Hello!"}
        with patch("app.config.settings.ollama_num_gpu", None), patch(
            "app.llm_runtime.ollama_client.requests.post", return_value=response
        ) as post:
            generate("Hello")
        self.assertNotIn("num_gpu", post.call_args.kwargs["json"]["options"])

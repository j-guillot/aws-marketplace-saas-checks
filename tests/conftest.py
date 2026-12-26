import pytest

TOPIC = "arn:aws:sns:us-east-1:000000000000:example-marketplace-topic"


@pytest.fixture
def topic_arn():
    return TOPIC

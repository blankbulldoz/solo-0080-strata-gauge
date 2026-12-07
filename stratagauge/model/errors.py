class GaugeError(Exception):
    def __init__(self, message, code='invalid', status=400, details=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details


def missing(kind):
    return GaugeError(f'找不到{kind}。', 'not_found', 404)


def conflict(message):
    return GaugeError(message, 'conflict', 409)

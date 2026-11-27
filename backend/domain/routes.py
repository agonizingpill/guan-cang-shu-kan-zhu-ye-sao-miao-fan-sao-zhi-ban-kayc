from domain.volumes_api import router as volumes
from domain.folio_checks_api import router as folio_checks
from domain.scan_benches_api import router as scan_benches
from domain.rescan_slots_api import router as rescan_slots
from domain.rescan_matching_api import router as rescan_matching
from domain.page_receipts_api import router as page_receipts

routers = (volumes, folio_checks, scan_benches, rescan_slots, rescan_matching, page_receipts,)

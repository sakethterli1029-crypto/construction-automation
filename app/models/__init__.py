"""Pydantic v2 row models mirroring every public table (Decimal-only numerics)."""
from app.models.cutover import (
    CutoverMaterialBaseline, CutoverProjectBaseline, CutoverSectionBoqBaseline,
    CutoverSubcontractorBaseline,
)
from app.models.masters import (
    CustomSection, EntityCreditLimit, MasterBoqItem, Project, RateAnalysisRecipe,
    SectionBoqAllocation, UserProjectAssignment, UserRole, WbsActivity, WbsDependency,
)
from app.models.procurement import (
    Material, MaterialConsumptionNorm, MaterialUnitConversion, ProjectSubcontractor,
    PurchaseOrder, PurchaseOrderLine, Subcontractor, SubcontractorWorkRate, Vendor,
)
from app.models.commercial import (
    BankInstrument, RaBill, RaBillLine, SitePettyCashExpense, SubcontractorAdvance,
    SubcontractorSettlement, SubcontractorSettlementLine, TreasuryTransaction, VendorInvoice,
)
from app.models.engineering import BarBendingSchedule, SurveyCrossSection
from app.models.stream1_work_done import EmbEntry, WorkDoneStaging
from app.models.stream2_material import (
    MaterialInwardStaging, MaterialIssue, MaterialIssueStaging, MaterialReceipt,
)
from app.models.stream3_attendance import AttendanceRegister, AttendanceStaging, TradeWageRate
from app.models.stream4_machinery import MachineryAsset, MachineryLog, MachineryLogStaging
from app.models.stream5_indent import SiteIndent, SiteIndentStaging
from app.models.stream6_hindrance import HindranceLog, HindranceStaging, VariationOrder
from app.models.stream7_qaqc import (
    CubeTestReminder, ItpQualityBaseline, PourBatch, QaQcCheck, QaQcStaging,
)

from app.models.approvals import ApprovalDecision, ApprovalRequest
from app.models.webhook import WhatsappWebhookEvent

# FK-safe insertion order; one model per public table.
ALL_MODELS = (
    EntityCreditLimit, RateAnalysisRecipe, UserRole, Vendor, Subcontractor, Project,
    UserProjectAssignment, MasterBoqItem, CustomSection, SectionBoqAllocation, WbsActivity,
    WbsDependency, Material, MaterialUnitConversion, MaterialConsumptionNorm, PurchaseOrder,
    PurchaseOrderLine, ProjectSubcontractor, SubcontractorWorkRate, CutoverProjectBaseline,
    CutoverSectionBoqBaseline, CutoverMaterialBaseline, CutoverSubcontractorBaseline,
    # Slice 4A masters
    TradeWageRate, MachineryAsset, ItpQualityBaseline, BankInstrument,
    # Streams #1/#2 (+ Phase 2 pour anchors: emb_entries.pour_batch_id FKs pour_batches)
    WorkDoneStaging, PourBatch, CubeTestReminder, EmbEntry, MaterialInwardStaging, MaterialReceipt,
    MaterialIssueStaging, MaterialIssue, WhatsappWebhookEvent,
    # Streams #3-#7
    AttendanceStaging, AttendanceRegister, MachineryLogStaging, MachineryLog, SiteIndentStaging,
    SiteIndent, HindranceStaging, HindranceLog, VariationOrder, QaQcStaging, QaQcCheck,
    # commercial / treasury / engineering
    VendorInvoice, SubcontractorAdvance, SitePettyCashExpense, TreasuryTransaction, RaBill, RaBillLine,
    SubcontractorSettlement, SubcontractorSettlementLine, BarBendingSchedule, SurveyCrossSection,
    # Slice 4B approval inbox
    ApprovalRequest, ApprovalDecision,
)
TABLE_ORDER = tuple(m.TABLE for m in ALL_MODELS)

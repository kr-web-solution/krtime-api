"""ORM models — import all so Alembic sees metadata."""

from app.models.attendance import (
    AttendanceAttempt,
    AttendanceChallenge,
    AttendanceFlag,
    AttendanceSession,
    IdempotencyKey,
)
from app.models.audit import AuditLog
from app.models.consent import ConsentNotice, ConsentRecord
from app.models.devices import DeviceEnrollmentCode, EmployeeDevice
from app.models.hr import (
    Holiday,
    HolidayCalendar,
    LeaveLedger,
    LeavePolicy,
    LeaveRequest,
    LeaveType,
    OvertimeRequest,
    RegularizationRequest,
    Shift,
)
from app.models.identity import LoginAttempt, RefreshToken, User
from app.models.kiosks import KioskProvisioningCode, OfficeKiosk
from app.models.notifications import Notification, PushToken
from app.models.org import Department, Designation, Office, Organization
from app.models.payroll import (
    EmployeeLoan,
    EmployeeSalaryItem,
    EmployeeSalaryRevision,
    LoanRepayment,
    PayrollAdjustment,
    PayrollLine,
    PayrollPeriod,
    PayrollRun,
    PayrollRunEmployee,
    Reimbursement,
    SalaryComponent,
    SalaryTemplate,
    SalaryTemplateItem,
    StatutoryRule,
)
from app.models.payslip import Payslip, PayslipBulkJob, PayslipVersion
from app.models.people import Employee, EmployeeHistory, EmployeeOfficeAssignment
from app.models.presence import PresenceAlert, PresenceEvent, PresenceSession
from app.models.rbac import Permission, Role, RolePermission, UserRole
from app.models.trusted_devices import DeviceChangeRequest, UserWorkstation

__all__ = [
    "Organization",
    "Office",
    "Department",
    "Designation",
    "User",
    "RefreshToken",
    "LoginAttempt",
    "Employee",
    "EmployeeOfficeAssignment",
    "EmployeeHistory",
    "Permission",
    "Role",
    "RolePermission",
    "UserRole",
    "AuditLog",
    "ConsentNotice",
    "ConsentRecord",
    "EmployeeDevice",
    "DeviceEnrollmentCode",
    "OfficeKiosk",
    "KioskProvisioningCode",
    "AttendanceChallenge",
    "AttendanceSession",
    "AttendanceAttempt",
    "AttendanceFlag",
    "IdempotencyKey",
    "PresenceSession",
    "PresenceEvent",
    "PresenceAlert",
    "Shift",
    "HolidayCalendar",
    "Holiday",
    "LeaveType",
    "LeavePolicy",
    "LeaveLedger",
    "LeaveRequest",
    "RegularizationRequest",
    "OvertimeRequest",
    "Notification",
    "PushToken",
    "SalaryComponent",
    "SalaryTemplate",
    "SalaryTemplateItem",
    "EmployeeSalaryRevision",
    "EmployeeSalaryItem",
    "StatutoryRule",
    "PayrollPeriod",
    "PayrollRun",
    "PayrollRunEmployee",
    "PayrollLine",
    "PayrollAdjustment",
    "EmployeeLoan",
    "LoanRepayment",
    "Reimbursement",
    "Payslip",
    "PayslipVersion",
    "PayslipBulkJob",
    "UserWorkstation",
    "DeviceChangeRequest",
]

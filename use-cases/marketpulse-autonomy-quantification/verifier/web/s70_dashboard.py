"""The authenticated Sigbot workspace and IAM console share one Envoy origin."""

from verifier.context import BaseVerifier, VerificationContext
from verifier.web.authguard import AuthguardBrowser
from verifier.web.journey import GatewayJourney
from verifier.web.sigbot import SigbotBrowser
from verifier.web.workflow import WorkflowBrowser


class E2ES70DashboardVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        from verifier.web.deployment import WebDeployment

        return WebDeployment.ensure(context)

    @staticmethod
    def init(context: VerificationContext):
        """A new browser registers and logs in through actual Authguard."""

    @staticmethod
    def verify(context: VerificationContext):
        return {"web": context.check("web", E2ES70DashboardVerifier._verify_web)}

    @staticmethod
    def _verify_web(context: VerificationContext):
        directory = context.report_root / "web"
        with GatewayJourney(context, directory) as journey:
            business = SigbotBrowser(context, journey)
            result = {
                "overview": business.overview(),
                "personal_settings": business.preferences(),
                "market": business.market(),
                "datasource": business.connection("datafeed"),
                "exchange": business.connection("exchange"),
                "workflow_events": business.workflow_events(),
                "workflow": WorkflowBrowser(context, journey, business).verify(),
                "notifications": business.notifications(),
                "workers": business.workers(),
            }
            AuthguardBrowser.access_management(context, journey.page, directory)
            journey.logout()
            result.update(journey.evidence())
        result["screenshots"] = [str(p) for p in sorted(directory.glob("*.png"))]
        return result

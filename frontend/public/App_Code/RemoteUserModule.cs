// Passes the signed-in Windows user to the backend in the X-Remote-User header.
//
// Why a module: URL Rewrite rules run before Windows Authentication, so a
// rewrite rule can't fill in the user ({LOGON_USER} etc. are still empty).
// This runs after authentication and changes the request's headers in place;
// the ARR proxy forwards them to the backend when it sends the request on.
//
// Deployed with the frontend: Vite copies frontend\public into dist and
// deploy\update.ps1 mirrors dist into the IIS site folder. IIS compiles
// App_Code on first use, so there is no build step. Registered in web.config
// (<modules>). Needs the IIS feature ASP.NET 4.x and an app pool running
// .NET CLR v4.0 in Integrated mode; deploy\setup-iis.ps1 sets both up.
//
// Written for the C# version the built-in compiler accepts (no ?. or $"").

using System;
using System.Web;

namespace CetlDashboard
{
    public class RemoteUserModule : IHttpModule
    {
        private const string HeaderName = "X-Remote-User";

        public void Init(HttpApplication application)
        {
            application.PostAuthenticateRequest += OnPostAuthenticateRequest;
        }

        private static void OnPostAuthenticateRequest(object sender, EventArgs e)
        {
            HttpContext context = ((HttpApplication)sender).Context;

            // Never trust a copy the browser sent.
            context.Request.Headers.Remove(HeaderName);

            if (context.User != null
                && context.User.Identity != null
                && context.User.Identity.IsAuthenticated
                && !String.IsNullOrEmpty(context.User.Identity.Name))
            {
                // e.g. EXAMPLE\jdoe
                context.Request.Headers.Set(HeaderName, context.User.Identity.Name);
            }
        }

        public void Dispose()
        {
        }
    }
}

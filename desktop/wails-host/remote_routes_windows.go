package main

import (
	"net/http"
	"regexp"
	"strings"
)

// Remote routes are limited to the account-bound browser and desktop API contracts.
const remoteID = `[a-zA-Z0-9_-]+`

var remoteCommonRoutes = map[string]*regexp.Regexp{
	http.MethodGet:    regexp.MustCompile(`^/(chat-search|chat-drafts|settings|tools|skills|knowledge/libraries|cognition/settings|conversations(/archived)?|chat/submissions/[a-zA-Z0-9-]{1,80}|cognition/messages/` + remoteID + `/extractions(/` + remoteID + `/diagnostic)?|(knowledge|cognition)/citations/` + remoteID + `|conversations/` + remoteID + `/(messages|message-window|active-run|workspace-files)|runs/` + remoteID + `/(observe|poll)|(chat-attachments|tool-artifacts)/` + remoteID + `(/(content|preview|layout))?)$`),
	http.MethodPost:   regexp.MustCompile(`^/(chat/(submit|telemetry)|conversations|runs|runs/` + remoteID + `/(cancel|tool-confirmation/` + remoteID + `/skip)|conversations/` + remoteID + `/(discussion/continue|messages/(` + remoteID + `/regenerate|delete))|connections/` + remoteID + `/activate|chat-attachments)$`),
	http.MethodPut:    regexp.MustCompile(`^/(chat-drafts/` + remoteID + `|settings(/theme)?|personas|conversations/` + remoteID + `/(title|pin|model|persona|memory|archive|workspace-active))$`),
	http.MethodDelete: regexp.MustCompile(`^/(conversations|connections|chat-attachments)/` + remoteID + `$`),
}

var remoteCognitionRoutes = map[string]*regexp.Regexp{
	http.MethodGet:    regexp.MustCompile(`^/cognition/(memories|entities|relations|graph|entities/` + remoteID + `|facts/(entity|relation)/` + remoteID + `)$`),
	http.MethodPost:   regexp.MustCompile(`^/cognition/(memories|entities|relations|facts/batch|entities/` + remoteID + `/merge(-preview)?|review/(memory|entity|relation)/` + remoteID + `|review-all/(memory|graph))$`),
	http.MethodPut:    regexp.MustCompile(`^/cognition/((memories|entities|relations|quality)/` + remoteID + `|retention/(memory|entity|relation)/` + remoteID + `)$`),
	http.MethodDelete: regexp.MustCompile(`^/cognition/facts/(memory|entity|relation)/` + remoteID + `$`),
}

var remoteDesktopRoutes = map[string]*regexp.Regexp{
	http.MethodGet:    regexp.MustCompile(`^/(messages/` + remoteID + `/model-inputs|cognition/recall-scopes|knowledge/(folders|embedding|libraries/` + remoteID + `/(documents|jobs)|documents/` + remoteID + `/preview))$`),
	http.MethodPost:   regexp.MustCompile(`^/(retrieval/test|cognition/recall-scopes/(preview|confirm)|knowledge/(folders/scan|rebuild-all(/cancel)?|embedding/test|libraries(/` + remoteID + `/documents)?|documents/` + remoteID + `/(update|rebuild)|jobs/` + remoteID + `/(cancel|retry)))$`),
	http.MethodPut:    regexp.MustCompile(`^/(cognition/recall-scopes|retrieval/knowledge/item-mark|knowledge/(folders|embedding|libraries/` + remoteID + `))$`),
	http.MethodDelete: regexp.MustCompile(`^/knowledge/(libraries|documents|jobs)/` + remoteID + `$`),
}

var remoteApprovalRoute = regexp.MustCompile(`^/runs/` + remoteID + `/((command-approval|workspace-approval)/` + remoteID + `|tool-confirmation/` + remoteID + `/enable)$`)

// remoteRouteAllowed checks the original path before any normalization or forwarding.
func remoteRouteAllowed(method, route string, desktop, admin bool) bool {
	if strings.ContainsAny(route, "%\\") || strings.Contains(route, "..") {
		return false
	}
	if method == http.MethodPost && remoteApprovalRoute.MatchString(route) {
		return admin
	}
	return matchesRemoteRoute(remoteCommonRoutes[method], route) ||
		matchesRemoteRoute(remoteCognitionRoutes[method], route) ||
		(desktop && matchesRemoteRoute(remoteDesktopRoutes[method], route))
}

// matchesRemoteRoute treats unsupported methods as denied.
func matchesRemoteRoute(rule *regexp.Regexp, route string) bool {
	return rule != nil && rule.MatchString(route)
}

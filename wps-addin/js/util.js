// 在后续 WPS 版本中，枚举会通过 Application.Enum 自动提供；这里保留最小兼容值。
var WPS_Enum = {
    msoCTPDockPositionLeft: 0,
    msoCTPDockPositionRight: 2
};

function GetUrlPath() {
    var url = document.location.toString();
    url = decodeURI(url);
    if (url.indexOf("/") !== -1) {
        url = url.substring(0, url.lastIndexOf("/"));
    }
    return url;
}

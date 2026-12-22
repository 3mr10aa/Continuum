"""WGS84 geodetic <-> ECEF <-> local ENU transformations; no implicit CRS guessing."""
from math import sin, cos, sqrt, radians, atan2
A=6378137.0
F=1/298.257223563
E2=F*(2-F)

def geodetic_to_ecef(latitude_deg, longitude_deg, ellipsoidal_height_m):
    if not (-90<=latitude_deg<=90) or not (-180<=longitude_deg<=180): raise ValueError('latitude/longitude outside WGS84 domain')
    lat,lon=radians(latitude_deg),radians(longitude_deg)
    n=A/sqrt(1-E2*sin(lat)**2)
    return ((n+ellipsoidal_height_m)*cos(lat)*cos(lon),(n+ellipsoidal_height_m)*cos(lat)*sin(lon),(n*(1-E2)+ellipsoidal_height_m)*sin(lat))

def ecef_to_enu(x,y,z,origin_latitude_deg,origin_longitude_deg,origin_height_m):
    ox,oy,oz=geodetic_to_ecef(origin_latitude_deg,origin_longitude_deg,origin_height_m)
    dx,dy,dz=x-ox,y-oy,z-oz; lat=radians(origin_latitude_deg); lon=radians(origin_longitude_deg)
    east=-sin(lon)*dx+cos(lon)*dy
    north=-sin(lat)*cos(lon)*dx-sin(lat)*sin(lon)*dy+cos(lat)*dz
    up=cos(lat)*cos(lon)*dx+cos(lat)*sin(lon)*dy+sin(lat)*dz
    return east,north,up

def geodetic_to_enu(latitude_deg,longitude_deg,height_m,origin_latitude_deg,origin_longitude_deg,origin_height_m):
    return ecef_to_enu(*geodetic_to_ecef(latitude_deg,longitude_deg,height_m),origin_latitude_deg,origin_longitude_deg,origin_height_m)

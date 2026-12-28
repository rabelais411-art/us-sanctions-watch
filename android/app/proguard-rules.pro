# Kotlin serialization uses annotations, nested companions and generated serializers.
-keepattributes *Annotation*,InnerClasses,EnclosingMethod,Signature
-keep @kotlinx.serialization.Serializable class com.sanctionswatch.app.** { *; }
-keepclassmembers class com.sanctionswatch.app.** {
    public static ** Companion;
    public kotlinx.serialization.KSerializer serializer(...);
}
-keep class com.sanctionswatch.app.**$Companion {
    public kotlinx.serialization.KSerializer serializer(...);
}
-keep class com.sanctionswatch.app.**$$serializer { *; }

# Room opens its generated database by name.
-keep class com.sanctionswatch.app.data.local.** { *; }
-keep class com.sanctionswatch.app.data.remote.** { *; }
-keep class * extends androidx.room.RoomDatabase { *; }

# OkHttp probes these optional TLS providers at runtime.
-dontwarn org.conscrypt.**
-dontwarn org.bouncycastle.**
-dontwarn org.openjsse.**
